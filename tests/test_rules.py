import pytest

from vyasa.brain import rules

CASES = [
    ("Hey Vyasa, set volume to 30", ("set_volume", {"level": 30})),
    ("volume to seventy five percent", ("set_volume", {"level": 75})),
    ("turn it up", ("change_volume", {"delta": 10})),
    ("quieter please", ("change_volume", {"delta": -10})),
    ("mute", ("mute", {"on": True})),
    ("pause the music", ("media_key", {"key": "play_pause"})),
    ("next song", ("media_key", {"key": "next"})),
    ("brightness 60", ("set_brightness", {"level": 60})),
    ("What's the time?", ("get_time", {})),
    ("how's my RAM", ("system_status", {})),
    ("lock the pc", ("lock_pc", {})),
    ("shut down in 10 minutes", ("shutdown", {"minutes": 10})),
    ("shutdown", ("shutdown", {"minutes": 0})),
    ("cancel the shutdown", ("cancel_shutdown", {})),
    ("set a timer for twenty five minutes for tea",
     ("set_timer", {"minutes": 25, "seconds": 0, "label": "tea"})),
    ("5 minute timer", ("set_timer", {"minutes": 5, "seconds": 0})),
    ("timer for 30 seconds", ("set_timer", {"minutes": 0, "seconds": 30})),
    ("take a note: call the bank", ("add_note", {"text": "call the bank"})),
    ("add milk to my todo list", ("add_todo", {"text": "milk"})),
    ("what's on my to do list", ("list_todos", {})),
    ("search for python asyncio tutorial", ("web_search", {"query": "python asyncio tutorial"})),
    ("open youtube.com", ("open_url", {"url": "youtube.com"})),
    ("open github dot com", ("open_url", {"url": "github dot com"})),
    ("open my downloads folder", ("open_folder", {"name": "downloads"})),
    ("open VS Code please", ("open_app", {"name": "vs code"})),
    ("chrome kholo", ("open_app", {"name": "chrome"})),
    ("close spotify", ("close_app", {"name": "spotify"})),
]


@pytest.mark.parametrize("text,expected", CASES)
def test_rules_match(text, expected):
    assert rules.match(text) == expected


@pytest.mark.parametrize("text", ["why is the sky blue", "tell me a joke", "how do transformers work"])
def test_chat_falls_through(text):
    assert rules.match(text) is None


@pytest.mark.parametrize("text", ["stop", "Never mind.", "vyasa cancel", "that's all"])
def test_stop_words(text):
    assert rules.is_stop(text)


def test_word_numbers():
    assert rules.num("forty two") == 42
    assert rules.num("a hundred") == 101 or rules.num("hundred") == 100


def test_hey_vyasa_with_commas_is_stripped():
    from vyasa.brain.rules import normalize
    assert normalize("Hey, Vyasa, open Chrome.") == "open chrome"
    assert normalize("Hello Vyasa, what time is it?") == "what time is it"


@pytest.mark.parametrize("text", ["Write a poem for me.", "Write me a short poem about the rain.", "Give me a shayari",
                                  "Can you compose a song for my mom?", "Make up a story about a dragon", "Tell me a joke"])
def test_creative_asks_are_chat_not_tools(text):
    from vyasa.brain import is_chat, router_pick_allowed
    assert rules.match(text) is None and is_chat(text)
    assert not router_pick_allowed(text, "type_text")       # a poem is never typed into some app


def test_writing_into_notepad_is_still_a_tool():
    assert rules.match("Write a poem in notepad")[0] == "write_file"


@pytest.mark.parametrize("text, args", [
    ("set a timer for half an hour", {"minutes": 30, "seconds": 0}),
    ("set a timer for one and a half minutes", {"minutes": 1, "seconds": 30}),
    ("set a timer for two and a half hours", {"minutes": 150, "seconds": 0}),
    ("Set a timer for 1.5 minutes.", {"minutes": 1, "seconds": 30}),
    ("set a timer for an hour", {"minutes": 60, "seconds": 0}),
])
def test_timer_fractions(text, args):
    assert rules.match(text) == ("set_timer", args)


def test_one_hundred_is_a_hundred():
    assert rules.match("volume to one hundred") == ("set_volume", {"level": 100})
