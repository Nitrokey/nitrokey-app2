import json
import sys
import unittest
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

from cryptography.exceptions import InvalidTag
from PySide6.QtCore import QCoreApplication

from nitrokeyapp.common_ui import CommonUi
from nitrokeyapp.secrets_tab import worker as secrets_worker
from nitrokeyapp.secrets_tab.worker import RestoreCredentialJob


class _FakeNk3:
    pass


class RestoreCredentialJobInvalidPassphraseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QCoreApplication.instance() or QCoreApplication(sys.argv)

    def _make_job(self, credential_backup: str) -> RestoreCredentialJob:
        common_ui = CommonUi()
        data = MagicMock()
        device = _FakeNk3()
        data.open.return_value = nullcontext(device)
        return RestoreCredentialJob(
            common_ui, MagicMock(), MagicMock(), data, credential_backup, "wrong-passphrase"
        )

    @patch.object(secrets_worker, "SecretsApp")
    @patch.object(secrets_worker, "NK3", _FakeNk3)
    def test_wrong_passphrase_reports_error_and_finishes_job(
        self, secrets_app_cls: MagicMock
    ) -> None:
        job = self._make_job(json.dumps({"EncryptedCXF": "data"}))
        secrets_app_cls.return_value.import_cxf.side_effect = InvalidTag()

        errors: list[str] = []
        job.common_ui.info.error.connect(errors.append)
        finished: list[bool] = []
        job.finished.connect(lambda: finished.append(True))
        restore_done: list[bool] = []
        job.credential_restore.connect(lambda: restore_done.append(True))

        job.restore_credential_backup(True)

        secrets_app_cls.return_value.import_cxf.assert_called_once()
        self.assertTrue(errors, "expected an error message to be shown")
        self.assertIn("incorrect passphrase", errors[0].lower())
        self.assertEqual(finished, [True], "job should emit finished exactly once")
        self.assertEqual(restore_done, [True], "credential_restore should be emitted")


if __name__ == "__main__":
    unittest.main()
