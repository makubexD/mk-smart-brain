"""What a handler wants sent. Apart from `bot`, so that the modules it calls can return it."""

from dataclasses import dataclass, field

from brain import layout, prompts


@dataclass(frozen=True)
class Call:
    """One call to the Bot API."""

    method: str
    params: dict = field(repr=False)  # the chat and the words


@dataclass(frozen=True)
class Outgoing:
    calls: tuple[Call, ...] = ()
    toast: str | None = field(default=None, repr=False)  # the answer to a tap
    redraw: bool = False  # messages were marked for editing
    asks: tuple[prompts.Question, ...] = ()  # questions to send after the calls


def edit(message: dict, text: str, keyboard: layout.Keyboard) -> Call:
    """Turn the tapped message into a screen."""
    # An edit without the keyboard would keep the old buttons.
    params = {"chat_id": message["chat"]["id"], "message_id": message["message_id"], "text": text}
    return Call("editMessageText", params | {"reply_markup": {"inline_keyboard": keyboard}})


def say(
    chat_id: int, text: str, keyboard: layout.Keyboard | None = None, *, reply_keyboard: dict | None = None
) -> Call:
    """A message takes one markup: `reply_keyboard`, under the text box, goes only where it has no buttons."""
    params = {"chat_id": chat_id, "text": text}
    if keyboard:
        params["reply_markup"] = {"inline_keyboard": keyboard}
    elif reply_keyboard:
        params["reply_markup"] = reply_keyboard
    return Call("sendMessage", params)
