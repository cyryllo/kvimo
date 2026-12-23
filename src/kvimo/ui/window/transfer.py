"""Import i eksport maszyn: wybór pliku, pytania, kopiowanie w tle z postępem.

Część okna głównego (MainWindow dziedziczy tę klasę). Kopiowanie korzysta z tej samej
blokady co klonowanie (self._cloning): naraz jedno, a program czeka z zamknięciem.
"""

from __future__ import annotations

import errno
import logging
import os
import threading
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QCoreApplication, QObject, pyqtSignal
from PyQt6.QtWidgets import QFileDialog

from kvimo.core import builder, diskimage, exporter, importer, machines, networks, storage
from kvimo.core.clone import CloneBlocked, CloneProblem
from kvimo.core.connection import LibvirtConnection
from kvimo.core.diskimage import DiskImage, ImageError
from kvimo.core.importer import Bundle, BundleError, Stage
from kvimo.core.machines import MachineError, MachineInfo, MachineProblem
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog, InfoDialog, show_error

log = logging.getLogger(__name__)

IMPORTING = "import"   # wartość self._cloning, gdy nie ma jeszcze maszyny (to nie UUID)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class _Bridge(QObject):
    # qint64: bajty ponad 2 GB nie mieszczą się w zwykłym int sygnału.
    changed = pyqtSignal(str, "qint64", "qint64")


class TransferMixin:
    """Akcje „Importuj” (górny pasek) i „Eksportuj do plików” (menu maszyny)."""

    _transfer_stop: threading.Event | None = None
    _transfer_dialog: Any = None

    # --- wspólne ----------------------------------------------------------------------

    def _transfer(self, owner: str, title: str, job: Callable[..., Any],
                  done: Callable[[Any], None], failure: str) -> None:
        """Uruchamia kopiowanie w tle. `job(report, cancelled)`, report(tekst, zrobione, razem)."""
        from kvimo.ui.transfer_dialog import ProgressDialog

        stop = threading.Event()
        dialog = ProgressDialog(self, title, stop.set)
        bridge = _Bridge(dialog)
        bridge.changed.connect(dialog.show_progress)
        self._transfer_stop, self._transfer_dialog = stop, dialog
        self._cloning = owner
        last = [("", -1)]

        def report(text: str, count: int, total: int) -> None:
            # Najwyżej tysiąc zmian na etap: przy dużym dysku kawałków są dziesiątki tysięcy.
            step = (text, count * 1000 // total if total else 0)
            if step != last[0]:
                last[0] = step
                bridge.changed.emit(text, count, total)

        def finished(result: Any) -> None:
            self._transfer_end()
            if self._quit_after_clone:
                self.quit_app()
                return
            done(result)

        def failed(exc: Exception) -> None:
            self._transfer_end()
            if not isinstance(exc, InterruptedError):
                self._transfer_failed(exc, failure)
            if self._quit_after_clone:
                self.quit_app()

        dialog.show()
        self.run_task(lambda: job(report, stop.is_set), finished, failed)

    def _transfer_end(self) -> None:
        self._cloning = ""
        if self._transfer_dialog is not None:
            self._transfer_dialog.finish()
        self._transfer_dialog = self._transfer_stop = None

    def _abort_transfer(self) -> None:
        """Zerwane połączenie: wynik zadania i tak przepadnie, więc kończymy je od razu."""
        if self._transfer_stop is not None:
            self._transfer_stop.set()
            self._transfer_end()

    def _transfer_failed(self, exc: Exception, failure: str) -> None:
        from kvimo.ui.transfer_dialog import image_error_text

        if isinstance(exc, ImageError):
            title, hint = image_error_text(exc.problem)
            ErrorDialog(self, title, hint, exc.details).exec()
        elif isinstance(exc, BundleError):
            ErrorDialog(self, _tr("Tego katalogu nie da się zaimportować"), _tr(
                "Brakuje w nim plików albo zostały zmienione. Skopiuj cały katalog po eksporcie "
                "jeszcze raz."), str(exc)).exec()
        elif isinstance(exc, CloneBlocked):
            reason = {
                CloneProblem.DISK_OUTSIDE_POOL: _tr(
                    "Dysk tej maszyny leży poza magazynem dysków, więc Kvimo nie może go "
                    "skopiować."),
                CloneProblem.SAVED_STATE: _tr(
                    "Maszyna ma zapisany stan pracy. Uruchom ją, wyłącz i spróbuj ponownie."),
            }[exc.problem]
            ErrorDialog(self, failure, reason, str(exc)).exec()
        elif isinstance(exc, PermissionError):
            ErrorDialog(self, failure, _tr("Nie masz praw do tego pliku albo katalogu."),
                        str(exc)).exec()
        elif isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            show_error(self, MachineError(MachineProblem.NO_SPACE, str(exc)), failure)
        else:
            show_error(self, exc, failure)

    # --- import -------------------------------------------------------------------------

    def import_machine(self) -> None:
        from kvimo.ui.transfer_dialog import ImportView, file_filter

        conn = self._connection
        if conn is None or self._clone_blocks("", "import"):
            return
        path, _ = QFileDialog.getOpenFileName(
            self, _tr("Wybierz plik dysku albo opis maszyny (kvimo-machine.xml)"),
            os.path.expanduser("~"), file_filter())
        if not path:
            return

        def work() -> tuple[bool, DiskImage | Bundle, ImportView]:
            ready = storage.pool_info(conn).status is storage.PoolStatus.READY
            host = builder.host_resources(conn)
            if importer.is_manifest(path):
                bundle = importer.read_bundle(path)
                return ready, bundle, ImportView(
                    host, importer.identity_free(conn, bundle.uuid),
                    frozenset(n.name for n in networks.list_networks(conn)))
            return ready, diskimage.inspect(path), ImportView(host)

        self.run_task(work, lambda found: self._import_ask(conn, *found),
                      lambda exc: self._transfer_failed(exc, _tr("Nie udało się odczytać pliku")))

    def _import_ask(self, conn: LibvirtConnection, ready: bool, source: DiskImage | Bundle,
                    view: Any) -> None:
        from kvimo.ui.transfer_dialog import ImportBundleDialog, ImportDiskDialog

        if not ready:
            ErrorDialog(self, _tr("Magazyn maszyn jeszcze nie działa"), _tr(
                "Otwórz „Obrazy płyt”, kliknij „Załóż magazyn maszyn” i zaimportuj plik "
                "ponownie.")).exec()
            return
        names = {i.name for u in self.machine_list.uuids() if (i := self.machine_list.info(u))}
        is_bundle = isinstance(source, Bundle)
        dialog = (ImportBundleDialog if is_bundle else ImportDiskDialog)(self, source, view, names)
        if dialog.exec() != dialog.DialogCode.Accepted or self._connection is not conn:
            return
        if self._clone_blocks("", "import"):
            return
        name = dialog.new_name()
        stages = {Stage.CONVERT: _tr("Przerabiam dysk"), Stage.UPLOAD: _tr("Wgrywam dysk"),
                  Stage.DEFINE: _tr("Zapisuję maszynę…")}
        if is_bundle:
            same = dialog.same.isChecked()
            hint = False
        else:
            spec, hint = dialog.spec(), dialog.needs_uefi_hint()

        def job(report: Any, cancelled: Any) -> MachineInfo:
            def progress(stage: Stage, count: int, total: int) -> None:
                report(stages[stage], count, total)

            uuid = (importer.import_bundle(conn, source, name, same, progress, cancelled)
                    if is_bundle else importer.import_disk(conn, spec, progress, cancelled))
            return machines.get_machine(conn, uuid)

        self._transfer(IMPORTING, _tr("Importuję maszynę „{name}”").format(name=name), job,
                       lambda info: self._import_done(info, hint),
                       _tr("Nie udało się zaimportować maszyny"))

    def _import_done(self, info: MachineInfo, uefi_hint: bool) -> None:
        from kvimo.ui.transfer_dialog import uefi_shell_steps

        self.machine_list.upsert(info)
        self._update_right()
        title = _tr("Maszyna „{name}” jest gotowa").format(name=info.name)
        if not self.isVisible():
            self.notify(title)
            return
        self.machine_list.select(info.uuid)
        if uefi_hint:
            InfoDialog(self, title, _tr(
                "Możesz ją uruchomić. Jeśli zamiast systemu pojawi się napis „Shell>”, trzeba "
                "raz wskazać, skąd ma startować."), steps=uefi_shell_steps(),
                steps_button=_tr("Pokaż, jak to zrobić")).exec()
        else:
            InfoDialog(self, title, _tr("Możesz ją uruchomić.")).exec()

    # --- eksport -------------------------------------------------------------------------

    def _export(self, conn: LibvirtConnection, info: MachineInfo) -> None:
        failure = _tr("Nie udało się wyeksportować maszyny")
        self.run_task(lambda: exporter.export_info(conn, info.uuid),
                      lambda found: self._export_ask(conn, info, found, failure),
                      lambda exc: self._transfer_failed(exc, failure))

    def _export_ask(self, conn: LibvirtConnection, info: MachineInfo,
                    found: exporter.ExportInfo, failure: str) -> None:
        from kvimo.ui.vm_details import size_text

        text = _tr("W wybranym miejscu powstanie katalog z dyskami i ustawieniami maszyny, około "
                   "{size}. Przeniesiesz go na inny komputer i wczytasz przyciskiem „Importuj”. "
                   "Snapshoty nie są kopiowane, tylko obecny stan.").format(
                       size=size_text(found.needed_bytes))
        if found.has_tpm:
            text += "\n\n" + _tr(
                "Zawartości modułu TPM nie da się skopiować. Jeśli dysk maszyny jest zaszyfrowany "
                "(BitLocker), najpierw zapisz klucz odzyskiwania.")
        ask = ConfirmDialog(self, _tr("Eksportuj maszynę „{name}”").format(name=info.name), text,
                            _tr("Wybierz miejsce…"))
        if ask.exec() != ask.DialogCode.Accepted:
            return
        parent = QFileDialog.getExistingDirectory(self, _tr("Gdzie zapisać maszynę"),
                                                  os.path.expanduser("~"))
        if not parent or self._connection is not conn or self._clone_blocks(info.uuid, "export"):
            return
        copying = _tr("Kopiuję dyski")

        def job(report: Any, cancelled: Any) -> str:
            return exporter.export_machine(conn, info.uuid, parent,
                                           lambda d, t: report(copying, d, t), cancelled)

        def done(folder: str) -> None:
            title = _tr("Maszyna „{name}” jest wyeksportowana").format(name=info.name)
            if self.isVisible():
                InfoDialog(self, title, _tr("Zapisano w katalogu:\n{folder}").format(
                    folder=folder)).exec()
            else:
                self.notify(title)

        self._transfer(info.uuid, _tr("Eksportuję maszynę „{name}”").format(name=info.name), job,
                       done, failure)
