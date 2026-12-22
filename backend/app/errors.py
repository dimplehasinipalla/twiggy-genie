"""One error type for business rules, shared by the REST API, the MCP tools and the agent.

`code` is stable and machine-readable (tests and the agent branch on it);
`message` is for the customer: the web page may show it as it is;
`hint` is for an AI agent only (what to do next). MCP tools and Genie get message + hint,
the REST API (which the web page shows) gets the message alone.
"""


class DomainError(Exception):
    def __init__(self, code: str, message: str, http_status: int = 400, hint: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.hint = hint

    @property
    def agent_text(self) -> str:
        return f"{self.message} {self.hint}".strip()

    def to_dict(self) -> dict:
        return {"error": self.code, "message": self.message}


def not_found(what: str, ident: str) -> DomainError:
    return DomainError("NOT_FOUND", f"No {what} with id {ident!r}.", 404)
