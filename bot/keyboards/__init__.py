from typing import Annotated

from pydantic import BeforeValidator

# Aiogram 3.17 decodes empty callback fields with defaults as None.
CallbackString = Annotated[str, BeforeValidator(lambda value: "" if value is None else value)]
