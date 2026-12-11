# pylint: disable=unused-argument

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncContextManager, Callable, Iterator, List, Optional

import pytest
from fastapi.testclient import TestClient
from pytest import MonkeyPatch

sys.path.insert(0, str(Path(__file__).resolve().parent))
# Several services have a `main.py`, so one left in sys.modules by another test
# would be imported in place of this service's.
_saved = sys.modules.pop("main", None)

import activation
import api_models
import generations
import main
import release_manifest
from host_commands import HostError

if _saved is not None:
    sys.modules["main"] = _saved
else:
    sys.modules.pop("main", None)

STORE = "/nix/store"
SYSTEM_ONE = f"{STORE}/{'1' * 32}-nixos-system-blueos-1.4.0"
SYSTEM_TWO = f"{STORE}/{'2' * 32}-nixos-system-blueos-1.5.0"
CREATED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

Activation = Callable[..., AsyncContextManager[None]]


def generation(number: int, toplevel: str, version: str) -> generations.Generation:
    return generations.Generation(
        id=number,
        toplevel=toplevel,
        created=CREATED,
        release={"version": version, "channel": "stable", "revision": "abc1234"},
        boot=generations.BootIdentity(kernel=f"{toplevel}/kernel"),
    )


def snapshot(profile: str = SYSTEM_TWO, state: Optional[dict[str, str]] = None) -> generations.Snapshot:
    return generations.Snapshot(
        current_toplevel=SYSTEM_TWO,
        profile_toplevel=profile,
        known_good_toplevel=SYSTEM_ONE,
        current_release={"version": "1.5.0"},
        current_boot=generations.BootIdentity(kernel=f"{SYSTEM_TWO}/kernel"),
        booted=generations.BootIdentity(kernel=f"{SYSTEM_TWO}/kernel"),
        generations=[generation(2, SYSTEM_TWO, "1.5.0"), generation(1, SYSTEM_ONE, "1.4.0")],
        state=state or {},
        last_switch_log=None,
    )


def serving(monkeypatch: MonkeyPatch, state: generations.Snapshot) -> None:
    async def fake_snapshot() -> generations.Snapshot:
        return state

    monkeypatch.setattr(generations, "snapshot", fake_snapshot)


def refusing_snapshot(monkeypatch: MonkeyPatch, message: str) -> None:
    async def failing() -> generations.Snapshot:
        raise HostError(message)

    monkeypatch.setattr(generations, "snapshot", failing)


class Outgoing:
    """Records what the endpoints asked the host to do."""

    def __init__(self) -> None:
        self.activated: List[tuple[str, object, object, bool, Optional[int]]] = []
        self.realised: List[str] = []
        self.deleted: List[int] = []
        self.reboot_required: bool = False
        self.published: List[api_models.Release] = []

    # pylint: disable=too-many-arguments
    async def activate(
        self, toplevel: str, selection: object, mode: object, reboot: bool, number: Optional[int] = None
    ) -> activation.Activation:
        self.activated.append((toplevel, selection, mode, reboot, number))
        return activation.Activation(toplevel, reboot, generations.SWITCH_LOG)

    async def realise(self, toplevel: str) -> None:
        self.realised.append(toplevel)

    async def delete_generation(self, number: int) -> None:
        self.deleted.append(number)

    async def is_system_closure(self, toplevel: str) -> bool:
        return True

    async def candidate_reboot_required(self, toplevel: str) -> bool:
        return self.reboot_required

    async def releases(self, url: Optional[str], board: str) -> List[api_models.Release]:
        return self.published


def host(monkeypatch: MonkeyPatch) -> Outgoing:
    outgoing = Outgoing()
    monkeypatch.setattr(activation, "activate", outgoing.activate)
    monkeypatch.setattr(activation, "realise", outgoing.realise)
    monkeypatch.setattr(activation, "delete_generation", outgoing.delete_generation)
    monkeypatch.setattr(activation, "is_system_closure", outgoing.is_system_closure)
    monkeypatch.setattr(generations, "candidate_reboot_required", outgoing.candidate_reboot_required)
    monkeypatch.setattr(release_manifest, "published", outgoing.releases)
    return outgoing


@pytest.fixture(name="client")
def fixture_client() -> Iterator[TestClient]:
    with TestClient(main.app) as test_client:
        yield test_client


def test_status_reports_the_running_generation_and_the_rollback_target(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    serving(monkeypatch, snapshot())

    body = client.get("/v1.0/status").json()

    assert body["current"]["generation"] == 2
    assert body["current"]["current"] is True
    assert body["known_good"]["generation"] == 1
    assert body["installed"] is None
    assert body["pending"] is None
    assert body["reboot_required"] is False
    assert body["rolled_back_from"] is None


def test_status_reports_a_generation_installed_but_not_running(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot(profile=SYSTEM_ONE))

    body = client.get("/v1.0/status").json()

    assert body["installed"]["version"] == "1.4.0"
    assert body["reboot_required"] is True


def test_status_publishes_the_pending_activation_and_the_failure(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot(state={"pending": SYSTEM_ONE, "mode": "boot", "rolledBackFrom": SYSTEM_TWO}))

    body = client.get("/v1.0/status").json()

    assert body["pending"] == {"toplevel": SYSTEM_ONE, "mode": "boot"}
    assert body["rolled_back_from"] == SYSTEM_TWO


def test_status_reports_a_pending_activation_without_a_mode_as_a_switch(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    serving(monkeypatch, snapshot(state={"pending": SYSTEM_ONE}))

    assert client.get("/v1.0/status").json()["pending"]["mode"] == "switch"


def test_status_answers_with_message_when_the_host_cannot_be_read(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    refusing_snapshot(monkeypatch, "commander is unreachable")

    response = client.get("/v1.0/status")

    assert response.status_code == 500
    assert response.json() == {"message": "commander is unreachable"}


def test_generations_are_listed_newest_first(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot())

    body = client.get("/v1.0/generations").json()

    assert [item["generation"] for item in body["generations"]] == [2, 1]
    assert body["generations"][1]["known_good"] is True


def test_activating_a_generation_hands_the_number_to_the_host(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot())
    outgoing = host(monkeypatch)

    response = client.post("/v1.0/generations/1/activate")

    # An older generation boots a different kernel, so activating it needs a reboot
    assert response.status_code == 202
    assert outgoing.activated == [
        (SYSTEM_ONE, activation.Selection.GENERATION, activation.ActivationMode.SWITCH, True, 1)
    ]
    assert response.json()["message"] == "Generation 1 is installed; reboot to boot into it."


def test_activating_an_unknown_generation_is_a_404(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot())

    response = client.post("/v1.0/generations/9/activate")

    assert response.status_code == 404
    assert response.json() == {"message": "there is no generation 9"}


def test_activating_for_the_next_boot_says_a_reboot_is_owed(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot())
    outgoing = host(monkeypatch)

    body = client.post("/v1.0/generations/1/activate", params={"mode": "boot"}).json()

    assert outgoing.activated[0][2] is activation.ActivationMode.BOOT
    assert body["reboot_required"] is True
    assert body["message"] == "Generation 1 is installed; reboot to boot into it."


def test_an_activation_mode_that_is_not_one_is_refused(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot())

    response = client.post("/v1.0/generations/1/activate", params={"mode": "sideways"})

    assert response.status_code == 422
    assert "switch" in response.json()["message"]


def test_deleting_the_running_generation_is_refused(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot())

    response = client.delete("/v1.0/generations/2")

    assert response.status_code == 409
    assert response.json() == {"message": "generation 2 is running"}


def test_deleting_the_rollback_target_is_refused(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot())

    response = client.delete("/v1.0/generations/1")

    assert response.status_code == 409
    assert response.json() == {"message": "generation 1 is the rollback target"}


def test_deleting_a_generation_asks_the_host_to_drop_it(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    state = generations.Snapshot(
        current_toplevel=SYSTEM_ONE,
        profile_toplevel=SYSTEM_ONE,
        known_good_toplevel=SYSTEM_ONE,
        generations=[generation(2, SYSTEM_TWO, "1.5.0"), generation(1, SYSTEM_ONE, "1.4.0")],
    )
    serving(monkeypatch, state)
    outgoing = host(monkeypatch)

    response = client.delete("/v1.0/generations/2")

    assert response.status_code == 204
    assert outgoing.deleted == [2]


def test_deleting_an_unknown_generation_is_a_404(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot())

    assert client.delete("/v1.0/generations/7").status_code == 404


def test_a_failed_deletion_reports_the_host_error(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    state = generations.Snapshot(current_toplevel=SYSTEM_ONE, generations=[generation(2, SYSTEM_TWO, "1.5.0")])
    serving(monkeypatch, state)

    async def failing(number: int) -> None:
        raise HostError("nix-env is busy")

    monkeypatch.setattr(activation, "delete_generation", failing)

    response = client.delete("/v1.0/generations/2")

    assert response.status_code == 500
    assert response.json() == {"message": "nix-env is busy"}


def test_restarting_switches_the_running_generation_to_itself(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot())
    outgoing = host(monkeypatch)

    body = client.post("/v1.0/restart").json()

    assert outgoing.activated == [
        (SYSTEM_TWO, activation.Selection.STORE, activation.ActivationMode.SWITCH, False, None)
    ]
    assert body["message"] == "Restarting the BlueOS services."


def test_releases_are_listed_for_the_board(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    outgoing = host(monkeypatch)
    outgoing.published = [api_models.Release(board="pi5", version="1.5.0", toplevel=SYSTEM_TWO)]

    body = client.get("/v1.0/releases").json()

    assert [release["version"] for release in body["releases"]] == ["1.5.0"]
    assert body["error"] is None


def test_an_unreachable_manifest_is_reported_next_to_the_empty_list(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    async def failing(url: Optional[str], board: str) -> List[api_models.Release]:
        raise ValueError("cannot reach the release manifest")

    monkeypatch.setattr(release_manifest, "published", failing)

    body = client.get("/v1.0/releases").json()

    assert body["releases"] == []
    assert body["error"] == "cannot reach the release manifest"


def test_activating_a_published_release_realises_it_before_switching(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    outgoing = host(monkeypatch)
    outgoing.published = [api_models.Release(board="pi5", version="1.5.0", toplevel=SYSTEM_TWO)]
    outgoing.reboot_required = True

    body = client.post("/v1.0/releases/1.5.0/activate").json()

    assert outgoing.realised == [SYSTEM_TWO]
    assert outgoing.activated[0][0] == SYSTEM_TWO
    assert body["message"] == "1.5.0 is installed; reboot to boot into it."


def test_activating_a_release_that_is_not_published_is_a_404(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    host(monkeypatch)

    response = client.post("/v1.0/releases/9.9.9/activate")

    assert response.status_code == 404
    assert "is not published for" in response.json()["message"]


def test_a_release_that_cannot_be_fetched_is_a_502(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    async def failing(url: Optional[str], board: str) -> List[api_models.Release]:
        raise ValueError("cannot reach the release manifest at https://example.test")

    monkeypatch.setattr(release_manifest, "published", failing)

    response = client.post("/v1.0/releases/1.5.0/activate")

    assert response.status_code == 502
    assert "cannot reach the release manifest" in response.json()["message"]


def test_downloading_a_release_only_realises_it(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    outgoing = host(monkeypatch)
    outgoing.published = [api_models.Release(board="pi5", version="1.5.0", toplevel=SYSTEM_TWO)]

    body = client.post("/v1.0/releases/1.5.0/download").json()

    assert outgoing.realised == [SYSTEM_TWO]
    assert not outgoing.activated
    assert body == {"toplevel": SYSTEM_TWO, "message": "Downloaded 1.5.0."}


def test_a_closure_that_is_not_a_store_path_is_refused_before_the_host_sees_it(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    outgoing = host(monkeypatch)

    response = client.post("/v1.0/toplevels/activate", json={"toplevel": "https://example.test/nixos-system"})

    assert response.status_code == 400
    assert not outgoing.realised
    assert "is not a /nix/store/<hash>-<name> path" in response.json()["message"]


@pytest.mark.parametrize("toplevel", [f"{STORE}/{'1' * 32}-nixos-system-blueos", f"{STORE}/{'0' * 32}-hello"])
def test_store_paths_are_recognised(toplevel: str) -> None:
    assert main.is_store_path(toplevel) is True


@pytest.mark.parametrize(
    "toplevel",
    [
        "",
        "/nix/store",
        f"{STORE}/{'1' * 31}-short-hash",
        f"{STORE}/{'e' * 32}-uses-a-forbidden-letter",
        f"{STORE}/{'1' * 32}-",
        f"{STORE}/{'1' * 32}-name/with/slash",
    ],
)
def test_anything_else_is_not_a_store_path(toplevel: str) -> None:
    assert main.is_store_path(toplevel) is False


def test_surrounding_whitespace_is_trimmed_before_the_path_is_judged() -> None:
    assert main.is_store_path(f"  {STORE}/{'1' * 32}-nixos-system-blueos\n") is True


def test_a_closure_that_is_not_a_system_is_refused(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    outgoing = host(monkeypatch)

    async def not_a_system(toplevel: str) -> bool:
        return False

    monkeypatch.setattr(activation, "is_system_closure", not_a_system)

    response = client.post("/v1.0/toplevels/activate", json={"toplevel": SYSTEM_TWO})

    assert response.status_code == 400
    assert response.json()["message"] == f"{SYSTEM_TWO} is not a NixOS system closure"
    assert outgoing.realised == [SYSTEM_TWO]


def test_activating_a_store_path_makes_it_a_generation(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    outgoing = host(monkeypatch)

    response = client.post("/v1.0/toplevels/activate", json={"toplevel": SYSTEM_TWO})

    assert response.status_code == 202
    assert outgoing.activated[0][0] == SYSTEM_TWO
    assert outgoing.activated[0][1] is activation.Selection.STORE
    assert response.json()["message"] == f"Switching to {SYSTEM_TWO}."


def test_a_closure_the_cache_does_not_have_is_a_502(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    async def failing(toplevel: str) -> None:
        raise HostError(f"{toplevel} is not available from the binary cache: no substituter")

    monkeypatch.setattr(activation, "realise", failing)

    response = client.post("/v1.0/toplevels/activate", json={"toplevel": SYSTEM_TWO})

    assert response.status_code == 502
    assert "not available from the binary cache" in response.json()["message"]


def test_a_switch_that_cannot_start_is_reported(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    serving(monkeypatch, snapshot())

    async def failing(
        toplevel: str, selection: object, mode: object, reboot: bool, number: Optional[int] = None
    ) -> activation.Activation:
        raise HostError("the activation could not be started: Failed to connect to bus")

    monkeypatch.setattr(activation, "activate", failing)

    response = client.post("/v1.0/generations/1/activate")

    assert response.status_code == 500
    assert "Failed to connect to bus" in response.json()["message"]


def test_the_root_names_the_service(client: TestClient) -> None:
    assert client.get("/").json() == {"service": "updates"}
