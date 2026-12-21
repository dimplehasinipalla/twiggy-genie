"""One error type for business rules, shared by the REST API, the MCP tools and the agent.

`code` is stable and machine-readable (tests and the agent branch on it);
`message` is written for a person, or an LLM, to read and act on.
"""


class DomainError(Exception):
    def __init__(self, code: str, message: str, http_status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status

    def to_dict(self) -> dict:
        return {"error": self.code, "message": self.message}


def not_found(what: str, ident: str) -> DomainError:
    return DomainError("NOT_FOUND", f"No {what} with id {ident!r}.", 404)
