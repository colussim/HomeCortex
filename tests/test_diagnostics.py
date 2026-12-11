# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import unittest

from services.diagnostics import report_failure


class DiagnosticsTests(unittest.TestCase):
    def test_provider_errors_retain_type_without_message_or_traceback(self):
        private = "synthetic confidential provider response"
        try:
            raise RuntimeError(private)
        except RuntimeError as error:
            with self.assertLogs("homecortex.boundary", level="WARNING") as captured:
                report_failure("Optional provider failed", error)
        self.assertNotIn(private, " ".join(captured.output))
        self.assertEqual(captured.records[0].error_type, "RuntimeError")
        self.assertIsNone(captured.records[0].exc_info)


if __name__ == "__main__":
    unittest.main()
