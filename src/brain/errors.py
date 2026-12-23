"""What an operation raises besides ValueError, for a value that cannot be accepted."""


class NotFound(Exception):
    """It does not exist, or it is not the user's: the two are not told apart."""


class ArchivedName(ValueError):
    """The name is held by an archived entry, which can be restored."""

    def __init__(self, entry_id):
        super().__init__("the name belongs to an archived entry")
        self.entry_id = entry_id
