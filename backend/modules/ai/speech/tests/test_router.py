from backend.modules.ai.router import router


def test_speech_router_is_registered() -> None:
    paths = {getattr(route, "path", "") for route in router.routes}
    assert "/audio/transcriptions" in paths
