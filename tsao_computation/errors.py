class TsaoError(Exception):
    """Base exception with user-actionable context."""


class ContractError(TsaoError):
    pass


class StateTransitionError(TsaoError):
    pass


class SecurityError(TsaoError):
    pass


class ProcessContainmentError(SecurityError):
    """Process cleanup was not confirmed; its resource lease cannot be reused."""


class ValidationError(TsaoError):
    pass
