class ServiceError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)


class DatabaseUnavailable(ServiceError):
    def __init__(self):
        super().__init__(
            503, "database_unavailable", "База временно недоступна, повторите запрос"
        )
