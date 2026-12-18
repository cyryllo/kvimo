"""Sieć: pasek wyłączonej sieci "default" i zakładka Sieć (karty maszyny,
sieci wirtualne, most na hoście).

Część okna głównego (MainWindow dziedziczy tę klasę). Metody korzystają z pól
okna (connection, details, machine_list, run_task...). Teksty przez _tr() z kontekstem
"MainWindow": tak jak przed wydzieleniem, więc tłumaczenia pasują bez zmian.
"""

from __future__ import annotations

import logging

from typing import Any

from PyQt6.QtCore import QCoreApplication

from kvimo.core import hostbridge, machines, networks
from kvimo.core.machines import MachineState
from kvimo.hw import hostnet
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog, show_error

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class NetworkMixin:
    """Sieć "default" (pasek pod nagłówkiem) i zakładka Sieć."""

    # --- sieć "default" ----------------------------------------------------------

    def check_network(self) -> None:
        """Sprawdza sieć "default" w tle i pokazuje albo chowa pasek z propozycją włączenia."""
        conn = self._connection
        if conn is None:
            return

        def done(info: networks.NetworkInfo) -> None:
            if info.status is networks.NetworkStatus.READY:
                self._network_banner.hide()
                return
            if info.status is networks.NetworkStatus.MISSING:
                text = _tr("Nie ma sieci wirtualnej „default”, więc maszyny nie będą miały "
                               "internetu. Program może ją założyć.")
            elif not info.active:
                text = _tr("Sieć wirtualna „default” jest wyłączona, więc maszyny nie będą "
                               "miały internetu.")
            else:
                text = _tr("Sieć wirtualna „default” nie włączy się sama po ponownym "
                               "uruchomieniu komputera.")
            self._network_text.setText(text)
            self._network_banner.show()

        self.run_task(lambda: networks.network_info(conn), done,
                      lambda exc: log.warning("Sprawdzenie sieci: %r", exc))

    def _enable_network(self) -> None:
        conn = self._connection
        if conn is None:
            return
        dialog = ConfirmDialog(
            self, _tr("Włączyć sieć dla maszyn?"),
            _tr("Program włączy sieć wirtualną „default” i ustawi, żeby startowała razem "
                    "z komputerem. Maszyny dostaną adresy 192.168.122.x i wyjdą do internetu "
                    "przez ten komputer, jak przez router (NAT).\n\n"
                    "Usługa libvirt założy w tym celu wirtualną kartę sieciową virbr0 "
                    "i reguły zapory. Możesz to później wyłączyć poleceniem:\n"
                    "virsh -c qemu:///system net-destroy default"),
            _tr("Włącz sieć"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self.run_task(lambda: networks.enable_network(conn), lambda _r: self.check_network(),
                      lambda exc: show_error(self, exc, _tr("Nie udało się włączyć sieci")))

    # --- sieć maszyny i sieci wirtualne --------------------------------------------

    def _on_network_shown(self) -> None:
        """Otwarto stronę Sieć w ustawieniach maszyny: wczytujemy karty i sieci."""
        if self.details.info is not None:
            self._load_network(self.details.info.uuid)

    def _load_network(self, uuid: str) -> None:
        conn = self._connection
        if conn is None:
            return
        from kvimo.ui.network_tab import NetworkView

        def work() -> NetworkView:
            info = machines.get_machine(conn, uuid)
            return NetworkView(
                nics=networks.list_nics(conn, uuid),
                networks=networks.list_networks(conn),
                uplink=hostnet.uplink(),
                bridge_exists=hostbridge.bridge_exists(),
                bridge_active=hostbridge.bridge_active(),
                suggested_subnet=networks.suggest_subnet(hostnet.used_subnets()),
                bridge_filtered=hostnet.bridge_traffic_filtered(),
                running=info.state in (MachineState.RUNNING, MachineState.PAUSED),
            )

        def done(view: NetworkView) -> None:
            info = self.details.info
            # Nie przebudowujemy kart, gdy użytkownik właśnie coś w nich wybiera
            # (odświeżanie co 5 s); wystarczy, że adresy się zgadzają.
            tab = self.details.network_tab
            if info is not None and info.uuid == uuid:
                if getattr(tab, "_view", None) != view:
                    tab._view = view
                    tab.set_view(info.name, view)
                    self.check_network()

        self.run_task(work, done, lambda exc: log.warning("Sieć maszyny %s: %r", uuid, exc))

    def _restart_info(self, needs_restart: bool) -> None:
        if needs_restart:
            ErrorDialog(self, _tr("Zadziała po ponownym uruchomieniu maszyny"),
                        _tr("Zmiana jest zapisana w ustawieniach maszyny. Wyłącz maszynę "
                                "i uruchom ją znowu, żeby zaczęła działać.")).exec()

    def _network_op(self, fn: Any, failure: str, uuid: str, restart_info: bool = True) -> None:
        def done(result: object) -> None:
            if restart_info and isinstance(result, bool):
                self._restart_info(result)
            self._load_network(uuid)
            self._load_details(uuid)

        self.run_task(fn, done, lambda exc: self._network_error(exc, failure))

    def _network_error(self, exc: Exception, failure: str) -> None:
        if isinstance(exc, networks.NetworkProblem):
            text = {
                "name": _tr("Nazwa może mieć litery bez polskich znaków, cyfry, „-” i „_” "
                                "(do 31 znaków)."),
                "name_taken": _tr("Sieć o tej nazwie już jest."),
                "subnet": _tr("Zakres adresów wpisz jak w przykładzie: 10.10.10.0/24."),
                "overlap": _tr("Ten zakres nachodzi na sieć, która już jest na tym komputerze "
                                   "({net}). Wybierz inny.").format(net=exc.details),
                "in_use": _tr("Z tej sieci korzysta działająca maszyna „{name}”. Najpierw ją "
                                  "wyłącz.").format(name=exc.details),
            }[exc.reason]
            ErrorDialog(self, failure, text).exec()
        elif isinstance(exc, hostbridge.BridgeProblem):
            text = {
                "no_nmcli": _tr("Most wymaga programu NetworkManager (nmcli)."),
                "no_uplink": _tr("Ten komputer nie ma teraz połączenia z siecią."),
                "wifi": _tr("Ten komputer łączy się przez Wi-Fi ({iface}). Most przez Wi-Fi "
                                "zwykle nie działa: punkt dostępowy odrzuca obce adresy. "
                                "Podłącz kabel albo użyj trybu „Jak przez router”."
                                ).format(iface=exc.details),
                "not_managed": _tr("Karty {iface} nie obsługuje NetworkManager, więc program "
                                       "nie utworzy mostu.").format(iface=exc.details),
                "failed": _tr("NetworkManager odmówił. Poprzednie połączenie zostało "
                                  "przywrócone."),
            }[exc.reason]
            ErrorDialog(self, failure, text, exc.details).exec()
        else:
            show_error(self, exc, failure)

    def _nic_apply(self, mac: str, target: networks.NicTarget) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self._network_op(lambda: networks.set_nic_target(conn, uuid, mac, target),
                         _tr("Nie udało się zmienić połączenia"), uuid)

    def _nic_add(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        target = networks.NicTarget("network", networks.DEFAULT_NETWORK)
        self._network_op(lambda: networks.add_nic(conn, uuid, target),
                         _tr("Nie udało się dodać karty"), uuid)

    def _nic_remove(self, mac: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        dialog = ConfirmDialog(self, _tr("Usunąć kartę sieciową?"),
                               _tr("Maszyna straci połączenie przez tę kartę."),
                               _tr("Usuń kartę"), danger=True)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        uuid = info.uuid
        self._network_op(lambda: networks.remove_nic(conn, uuid, mac),
                         _tr("Nie udało się usunąć karty"), uuid)

    def _network_create(self, name: str, internet: bool, subnet: str, dhcp: bool) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid

        def work() -> None:
            networks.create_network(conn, name, internet, subnet, dhcp, hostnet.used_subnets())

        def done(_r: object) -> None:
            self.details.network_tab.section.reset_form()
            self._load_network(uuid)

        self.run_task(work, done,
                      lambda exc: self._network_error(exc, _tr("Nie udało się utworzyć sieci")))

    def _network_delete(self, name: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        dialog = ConfirmDialog(
            self, _tr("Usunąć sieć „{name}”?").format(name=name),
            _tr("Maszyny podłączone do tej sieci stracą przez nią połączenie, dopóki nie "
                    "wybierzesz im innej sieci."), _tr("Usuń sieć"), danger=True)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self._network_op(lambda: networks.delete_network(conn, name),
                         _tr("Nie udało się usunąć sieci"), info.uuid, restart_info=False)

    def _bridge_create(self) -> None:
        info = self.details.info
        if info is None:
            return
        uuid = info.uuid

        def show_plan(plan: hostbridge.BridgePlan) -> None:
            warning = ""
            if hostnet.bridge_traffic_filtered():
                warning = "\n\n" + _tr(
                    "Uwaga: zapora tego komputera filtruje ruch mostów (często po instalacji "
                    "Dockera). Maszyny w moście mogą nie mieć sieci, dopóki to się nie zmieni.")
            dialog = ConfirmDialog(
                self, _tr("Utworzyć most na tym komputerze?"),
                _tr("Program przełączy połączenie „{old}” (karta {iface}) na most {bridge}. "
                        "Na kilka sekund komputer straci sieć, potem dostanie ten sam adres "
                        "co teraz.\n\n"
                        "Przed zmianą program zapisze kopię ustawień połączenia w "
                        "~/.config/kvimo/kopie/. Most usuniesz przyciskiem „Usuń most…”, "
                        "który przywraca poprzednie połączenie.\n\n"
                        "Polecenia, które zostaną wykonane:\n{commands}").format(
                    old=plan.old_name, iface=plan.uplink, bridge=hostbridge.BRIDGE,
                    commands=hostbridge.preview(plan)) + warning,
                _tr("Utwórz most"))
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            self.run_task(lambda: hostbridge.apply(plan), lambda _r: self._load_network(uuid),
                          lambda exc: self._network_error(exc, _tr("Nie udało się utworzyć mostu")))

        self.run_task(hostbridge.plan, show_plan,
                      lambda exc: self._network_error(exc, _tr("Nie można utworzyć mostu")))

    def _bridge_remove(self) -> None:
        info = self.details.info
        if info is None:
            return
        dialog = ConfirmDialog(
            self, _tr("Usunąć most z tego komputera?"),
            _tr("Program przywróci poprzednie połączenie komputera. Na kilka sekund komputer "
                    "straci sieć. Maszyny podłączone do mostu stracą połączenie, dopóki nie "
                    "wybierzesz im innego trybu."), _tr("Usuń most"), danger=True)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        uuid = info.uuid
        self.run_task(hostbridge.remove, lambda _r: self._load_network(uuid),
                      lambda exc: self._network_error(exc, _tr("Nie udało się usunąć mostu")))
