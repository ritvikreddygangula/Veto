class PolicyError(Exception):
    """A policy file or policy is invalid. Always names the file."""

    def __init__(self, file: str, policy_id: str | None, reason: str) -> None:
        self.file = file
        self.policy_id = policy_id
        self.reason = reason
        super().__init__(file, policy_id, reason)

    def __str__(self) -> str:
        if self.policy_id is None:
            return f"{self.file}: {self.reason}"
        return f"{self.file}: policy {self.policy_id}: {self.reason}"
