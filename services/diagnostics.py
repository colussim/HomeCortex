# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import logging


def report_failure(event: str, error: BaseException) -> None:
    logging.getLogger("homecortex.boundary").warning(
        event, extra={"error_type": type(error).__name__}
    )
