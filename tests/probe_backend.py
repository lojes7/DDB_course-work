"""Transport-only test double for the named barrier integration test."""

from src.probes import hit


class ProbeFixture:
    def __init__(self, folder):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def execute(self, action, args):
        if action == "park":
            hit(self.folder, "test_barrier", purpose="transport regression")
        return args

    def close(self):
        pass


def open_backend(root, role):
    return ProbeFixture(root / role)
