"""Szablony: wyłączone maszyny, które służą tylko jako wzorzec dla nowych.

CO: oznacza maszynę jako szablon i cofa oznaczenie. Maszynę z szablonu robi
core/clone.py (pełna kopia dysków, więc nie zależy ona potem od szablonu).

DLACZEGO nie da się go uruchomić: każdy start zmienia dysk, a z nim wszystkie
maszyny utworzone później. Pilnują tego machines.start() i set_autostart().
"""

from __future__ import annotations

import logging

from kvimo.core import machines
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import KVIMO_NS, MachineState, call, lookup, require_state

log = logging.getLogger(__name__)


def set_template(conn: LibvirtConnection, uuid: str, enabled: bool) -> None:
    """Zmienia wyłączoną maszynę w szablon albo z powrotem w zwykłą maszynę."""
    libvirt = machines._libvirt()
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Zmiana w szablon")
    if enabled:
        # Najpierw autostart: libvirt włączyłby szablon razem z komputerem.
        machines.set_autostart(conn, uuid, False)
    call("Oznaczenie szablonu", lambda: dom.setMetadata(
        libvirt.VIR_DOMAIN_METADATA_ELEMENT, "<machine template='yes'/>" if enabled else None,
        "kvimo", KVIMO_NS, libvirt.VIR_DOMAIN_AFFECT_CONFIG))
    log.info("Maszyna %s: szablon %s", uuid, "tak" if enabled else "nie")
