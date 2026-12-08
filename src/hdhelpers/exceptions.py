from typing import Any


class HelperException(Exception):
    """Exception for reporting errors to hetida designer.

    Attributes:
        error_code (int | str): Error identifier; an empty string if unspecified.
        extra_information (dict | None): Optional details for the error handler.
    """

    __is_hetida_designer_exception__ = True

    def __init__(
        self,
        *args: Any,
        error_code: int | str = "",
        extra_information: dict | None = None,
        **kwargs: Any,
    ) -> None:
        if not isinstance(error_code, int | str):
            raise ValueError("The HelperException.error_code must be int or string!")
        self.error_code = error_code
        self.extra_information = extra_information
        super().__init__(*args, **kwargs)


class MissingMetadataError(HelperException, ValueError):
    """Raised when required metadata is missing, e.g. a property a component needs.

    A ValueError, so that code catching ValueError keeps working, and a HelperException, so that
    hetida designer reports the message as error of the component.
    """


class InsufficientPlottingData(HelperException):
    """Raised when a plot component has insufficient data to produce a meaningful plot.

    Frontends can handle this by displaying a message instead of an empty plot.
    """
