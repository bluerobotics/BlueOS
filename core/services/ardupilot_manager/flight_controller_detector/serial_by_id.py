from pathlib import Path
from typing import Optional


class SerialById:
    BY_ID_DIR = Path("/dev/serial/by-id")

    def __init__(self, path: str) -> None:
        # udev re-points the by-id link to the new device node when the device re-enumerates
        device = Path(path).resolve()
        self.link: Optional[str] = next(
            (str(link) for link in self.BY_ID_DIR.glob("*") if link.resolve() == device), None
        )

    def current_path(self) -> Optional[str]:
        if not self.link:
            return None
        try:
            # A node that is gone is the signal, not an error
            return str(Path(self.link).resolve(strict=True))
        except OSError:
            return None
