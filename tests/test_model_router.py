import unittest
from contextlib import contextmanager, nullcontext
from unittest.mock import patch

from ai_agent.core.gateway import GatewayError
from ai_agent.core.model_router import ModelRouter


class ModelRouterTests(unittest.TestCase):
    def test_cold_route_waits_for_readiness_inside_switch_phase(self):
        router = ModelRouter("http://127.0.0.1:8080")
        observed = []
        states = iter(["unloaded", "loading", "loaded"])

        def request(path, **options):
            if path == "/models/load":
                observed.append(("load", options["payload"]["model"]))
                return {"success": True}
            state = next(states)
            observed.append(state)
            return {"data": [{"id": "test", "status": {"value": state}}]}

        @contextmanager
        def switching(model):
            observed.append(("start", model))
            yield
            observed.append("ready")

        with patch.object(router, "_request", side_effect=request), patch("ai_agent.core.model_router.sleep"):
            router.prepare("test", switching)
        self.assertEqual(observed, ["unloaded", ("start", "test"), ("load", "test"), "loading", "loaded", "ready"])

    def test_warm_route_and_standalone_server_skip_switch(self):
        router = ModelRouter("http://127.0.0.1:8080")
        for entry in ({"id": "test", "status": {"value": "loaded"}}, {"id": "test"}):
            with self.subTest(entry=entry), patch.object(router, "_request", return_value={"data": [entry]}) as request:
                router.prepare("test", lambda _: self.fail("Unexpected switch"))
                request.assert_called_once_with("/models", timeout=2)

    def test_router_failure_stops_before_work(self):
        router = ModelRouter("http://127.0.0.1:8080")
        with patch.object(router, "_state", side_effect=["unloaded", "unloaded"]), patch.object(router, "_request"):
            with self.assertRaisesRegex(GatewayError, "не загрузил"):
                router.prepare("test", lambda _: nullcontext())
