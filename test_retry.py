import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call
from retry import *

NAME = 'test-vm'

class ServiceError(Exception):
    def __init__(self, status, message=""):
        self.status, self.message = status, message

class RetryTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.service_error = ServiceError
        self.api.transport_error = OSError
        self.api.instances.return_value = []
        self.s = {k:"sample" for k in ("compartment", "subnet", "ad", "attempt_id", "arm_image", "amd_image", "ssh_public_key")}
        self.s["instance_name"] = NAME
        self.sleep = Mock()

    def execute(self, dry=False):
        return run(self.api, self.s, dry=dry, sleep=self.sleep)

    def test_read_only(self):
        self.assertEqual(self.execute(True), "read_check_ok")
        self.api.launch.assert_not_called()
        self.api.notify.assert_not_called()

    def test_existing_running(self):
        instance = SimpleNamespace(display_name=NAME, lifecycle_state="RUNNING")
        self.api.instances.return_value = [instance]
        self.assertEqual(self.execute(), "ready")
        self.api.notify.assert_called_once_with(instance)
        self.api.launch.assert_not_called()

    def test_existing_provisioning(self):
        self.api.instances.return_value = [SimpleNamespace(display_name=NAME, lifecycle_state="PROVISIONING")]
        self.assertEqual(self.execute(), "exists_not_running")
        self.api.launch.assert_not_called()

    def test_multiple_instances(self):
        self.api.instances.return_value = [SimpleNamespace(display_name=NAME, lifecycle_state="RUNNING")] * 2
        with self.assertRaises(RuntimeError):
            self.execute()
        self.api.launch.assert_not_called()

    def test_arm_ok(self):
        self.assertEqual(self.execute(), "launch_accepted")
        self.api.launch.assert_called_once_with(ARM, token_for(self.s, ARM))

    def test_amd_only_after_confirmed_capacity(self):
        self.api.launch.side_effect = [ServiceError(500, "Out of host capacity."), None]
        self.assertEqual(self.execute(), "launch_accepted")
        self.sleep.assert_called_once_with(20)
        self.assertEqual(self.api.instances.call_count, 2)
        self.assertEqual(self.api.launch.call_args_list, [call(ARM, token_for(self.s, ARM)), call(AMD, token_for(self.s, AMD))])

    def test_rate_limit(self):
        self.api.launch.side_effect = ServiceError(429)
        self.assertEqual(self.execute(), "rate_limited")
        self.assertEqual(self.api.launch.call_count, 1)

    def test_ambiguous(self):
        for error in (ServiceError(500, "unknown"), TimeoutError()):
            with self.subTest(error=error):
                self.api.launch.reset_mock()
                self.api.launch.side_effect = error
                self.assertEqual(self.execute(), "ambiguous_launch")
                self.assertEqual(self.api.launch.call_count, 1)

    def test_both_capacity(self):
        self.api.launch.side_effect = ServiceError(500, "Out of host capacity")
        self.assertEqual(self.execute(), "no_capacity")

    def test_active_between_shapes(self):
        self.api.instances.side_effect = [[], [SimpleNamespace(display_name=NAME, lifecycle_state="PROVISIONING")]]
        self.api.launch.side_effect = ServiceError(500, "Out of host capacity")
        self.assertEqual(self.execute(), "exists_not_running")
        self.assertEqual(self.api.launch.call_count, 1)

if __name__ == "__main__":
    unittest.main()
