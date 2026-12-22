"""Client lobby menu logic: what the host's keys and clicks send in LOBBY_SETTINGS (v9: presets only)."""
from __future__ import annotations

from client.lobby_menu import PRESET_MINUTES, LobbyMenu


def lobby(duration: int = 300, host: int = 1, count: int = 1, mode: str = "random",
          picks: tuple[str, ...] = ()) -> dict:
    return {"players": [{"id": 1, "name": "Ann", "ready": False}, {"id": 2, "name": "Bob", "ready": True},
                        {"id": 3, "name": "Cid", "ready": True}],
            "host_id": host, "settings": {"hunter_count": count, "hunter_mode": mode, "hunters": list(picks),
                                          "duration_s": duration}}


def test_host_flag() -> None:
    assert LobbyMenu.is_host(lobby(), 1) and not LobbyMenu.is_host(lobby(), 2)
    assert not LobbyMenu.is_host(None, 1) and not LobbyMenu.is_host(lobby(), None)


def test_hunter_count_mode_and_labels() -> None:
    assert [LobbyMenu.cycle_hunter_count(lobby(count=c)) for c in (1, 2, 3)] == [2, 3, 1]
    assert LobbyMenu.cycle_hunter_count(lobby(), step=-1) == 3
    assert LobbyMenu.hunter_count({"settings": {"hunter_count": 9}}) == 1       # nonsense: the default
    assert LobbyMenu.hunter_count(None) == 1 and LobbyMenu.hunter_mode(None) == "random"
    assert LobbyMenu.cycle_mode(lobby()) == "host" and LobbyMenu.cycle_mode(lobby(mode="host")) == "random"
    assert LobbyMenu.count_label(1) == "1 Hunter" and LobbyMenu.count_label(3) == "3 Hunters"
    assert LobbyMenu.mode_label("host") == "Host picks" and LobbyMenu.mode_label("random") == "Random"
    assert LobbyMenu.needed_players(1) == 2 and LobbyMenu.needed_players(3) == 4
    assert LobbyMenu.base(lobby(duration=420)) == {"duration_s": 420}


def test_toggle_pick_adds_removes_and_moves_a_full_pick() -> None:
    assert LobbyMenu.toggle_pick(lobby(count=2, mode="host"), "Ann") == ["Ann"]
    assert LobbyMenu.toggle_pick(lobby(count=2, mode="host", picks=("Ann",)), "bob") == ["Ann", "bob"]
    assert LobbyMenu.toggle_pick(lobby(count=2, mode="host", picks=("Ann", "Bob")), "ann") == ["Bob"]  # un-pick
    assert LobbyMenu.toggle_pick(lobby(count=2, mode="host", picks=("Ann", "Bob")), "Cid") == ["Bob", "Cid"]
    assert LobbyMenu.toggle_pick(lobby(count=1, mode="host", picks=("Ann",)), "Cid") == ["Cid"]   # 1 Hunter: moves
    assert LobbyMenu.picked({"settings": {"hunters": "Ann"}}) == []                              # nonsense


def test_time_cycles_through_the_presets_only() -> None:
    assert PRESET_MINUTES == (2, 3, 5, 7, 10)
    seen, d = [], 120
    for _ in range(5):
        d = LobbyMenu.cycle_time(lobby(duration=d))
        seen.append(d // 60)
    assert seen == [3, 5, 7, 10, 2]                               # no "Custom" stop any more
    assert LobbyMenu.cycle_time(lobby(duration=120), step=-1) == 600
    assert LobbyMenu.time_label(420) == "7 min"


def test_admin_set_time_snaps_to_the_next_preset() -> None:
    assert LobbyMenu.cycle_time(lobby(duration=240)) == 300          # 4 -> 5
    assert LobbyMenu.cycle_time(lobby(duration=240), step=-1) == 180  # 4 -> 3
    assert LobbyMenu.cycle_time(lobby(duration=900)) == 120          # 15 -> wraps to 2
    assert LobbyMenu.cycle_time(lobby(duration=60), step=-1) == 600  # 1 -> wraps to 10
    assert LobbyMenu.time_label(660) == "11 min"                                  # shown as it is
