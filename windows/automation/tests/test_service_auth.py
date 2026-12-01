import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from automation import server, launcher


class ServiceAuthTests(unittest.TestCase):
    def test_duplicate_start_preserves_live_token(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(server, "RUNTIME", Path(directory)), \
                patch.object(launcher, "RUNTIME", Path(directory)), \
                patch.object(server, "PORT", 0):
            first = server.make_server()
            port = first.server_address[1]
            token = (Path(directory) / "token.txt").read_text()
            thread = threading.Thread(target=first.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.object(server, "PORT", port), patch.object(launcher, "PORT", port):
                    self.assertTrue(launcher.existing_service_available())
                    with self.assertRaises(OSError):
                        server.make_server()
                    self.assertEqual(token, (Path(directory) / "token.txt").read_text())
                    request = Request(f"http://127.0.0.1:{port}/api/status",
                                      headers={"X-Azur-Automation": token})
                    with urlopen(request) as response:
                        self.assertEqual(json.load(response)["job"]["status"], "idle")
                    request = Request(f"http://127.0.0.1:{port}/api/scan/start", data=b"{}",
                                      headers={"X-Azur-Automation": "stale"})
                    with self.assertRaises(HTTPError) as error:
                        urlopen(request)
                    self.assertEqual(error.exception.code, 403)
            finally:
                first.shutdown()
                first.server_close()
                thread.join()


if __name__ == "__main__":
    unittest.main()
