import json
import time
from collections import namedtuple
from datetime import datetime, timedelta

import Photos
from App_Log import log
from Config import CLAUDE_API_KEY_PATH, CLAUDE_CONNECT_TIMEOUT_SECONDS, CLAUDE_MODEL, CLAUDE_TIMEOUT_SECONDS

'''
asks Claude (Config.CLAUDE_MODEL, Sonnet 5.5) to check an image, through the official Anthropic SDK:
  - check_library_photo(path): is this a photo taken at a library? (Library.py; prompt LIBRARY_PROMPT below)
  - read_treadmill_minutes(path, min_minutes): the TIME reading on the treadmill's display (Treadmill.py, v1.7;
    prompt TREADMILL_PROMPT below, written from the example photo in example_images/)
  - check_subgoal_proof(path, prompt, name, ...): does this image prove the subgoal is done? (Long_Term_Goals.py)
    Its prompt is secret: it lives in the goals secrets file ("ai_prompt_goal_proof") and the caller passes
    it in, because no generic wording of it avoids saying what the goal is about.

Every answer is structured output (output_config.format with a JSON schema), so the reply is always JSON
with exactly the fields below, never prose; the code then decides approve / reject from those fields with
plain rules. A refused request is re-run server-side on a fallback model (the server-side-fallback beta,
fallbacks="default"); a refusal that survives that is reported as an error.

The API key is read from Config.CLAUDE_API_KEY_PATH (outside the repo; just the key on one line, or
key=value). Images are sent as JPEG via Photos.jpeg_base64 (JPEG/PNG files, resized locally first).

Errors raise VisionError with a message for a popup; `temporary` says whether trying again later could work
(offline, rate limit, Claude overloaded) as opposed to a missing key or a refused image. A check gives up after
Config.CLAUDE_TIMEOUT_SECONDS (1 minute) in all, retries included, so a dead network doesn't hold the
"Checking the photo" popup for minutes; the photo is then pending and retried later (Library.py).
'''

MAX_TOKENS = 8000
EFFORT = "medium"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TRIES = 3  # within CLAUDE_TIMEOUT_SECONDS in all
RETRY_PAUSE_SECONDS = 2  # 2 s before the 2nd try, 4 s before the 3rd
MIN_TRY_SECONDS = 10  # don't start a try with less time than this left

Verdict = namedtuple("Verdict", "approved reason fields")


class VisionError(Exception):
    def __init__(self, message, temporary=False):
        super().__init__(message)
        self.temporary = temporary


LIBRARY_PROMPT = """You verify photos for a personal accountability app. The user has to prove they are at a \
local public library today by taking a photo there with their phone. Decide whether this photo was taken at a \
library.

Set is_library to true only when the photo clearly shows a library:
- the outside of a library building, with the library's name or the word "Library" visible on the building or on \
a sign in front of it, or
- the inside of a building that is unmistakably a library: rows of library shelving, library signage, a \
circulation or checkout desk, study tables among the shelves, and similar.

Set is_library to false when it isn't clearly a library. That includes a home or office bookshelf, a bookstore, a \
classroom, a cafe, a photo of a screen or monitor, a photo of a printed picture, a screenshot, an image of a \
library found online, and a photo too dark, blurry or cropped to tell.

confidence is "high" when you are sure of your answer and "low" otherwise. reason is one short sentence the user \
will see, saying what you saw."""

LIBRARY_SCHEMA = {
    "type": "object",
    "properties": {
        "is_library": {"type": "boolean"},
        "confidence": {"type": "string", "enum": ["high", "low"]},
        "reason": {"type": "string"},
    },
    "required": ["is_library", "confidence", "reason"],
    "additionalProperties": False,
}

TREADMILL_PROMPT = """You read one number off a photo of a walking treadmill's display, for a personal app that checks \
the user walked on their desk treadmill. The only number that matters is the TIME reading, in minutes.

The display is a dark panel with glowing blue seven-segment digits. Green labels above the digits read, from left \
to right: SPEED (mph), CALORIES (kcal), TIME (min), DISTANCE (mi). There is a wide empty black gap between \
CALORIES and TIME.

The trap: the TIME reading is always exactly 2 digits, and it sits so close to the DISTANCE digits that the two look \
like one long number. TIME is only the first 2 digits after the gap, under the TIME label; everything after those 2 \
digits is DISTANCE. For example, if the digits after the gap read "0100.02", TIME is 01 (1 minute) and DISTANCE is \
00.02 miles. If they read "2301.15", TIME is 23 minutes.

Set minutes to the TIME reading as a whole number (01 -> 1, 23 -> 23). Ignore speed, calories and distance \
completely. Set minutes to -1 when you can't read the TIME digits with certainty: no treadmill display in the \
photo, the TIME digits cut off, blurred, covered or washed out by glare, or a photo of a screen or of a printed \
picture. Don't guess a digit you can't see clearly.

reason is one short sentence the user will see, e.g. "The TIME reading shows 23 minutes." or why it couldn't be \
read."""

TREADMILL_SCHEMA = {
    "type": "object",
    "properties": {
        "minutes": {"type": "integer"},  # -1 = couldn't read it
        "reason": {"type": "string"},
    },
    "required": ["minutes", "reason"],
    "additionalProperties": False,
}

# the fields the secret subgoal proof prompt (ai_prompt_goal_proof) tells Claude to fill in: keep the two in step
GOAL_PROOF_SCHEMA = {
    "type": "object",
    "properties": {
        "passed": {"type": "boolean"},
        "proof_date": {"type": "string"},  # MM-DD-YYYY, or "" if the image shows no date
        "name_match": {"type": "boolean"},
        "confidence": {"type": "string", "enum": ["high", "low"]},
        "reason": {"type": "string"},
    },
    "required": ["passed", "proof_date", "name_match", "confidence", "reason"],
    "additionalProperties": False,
}


def _api_key():
    try:
        with open(CLAUDE_API_KEY_PATH, "r", encoding="utf-8-sig") as f:
            lines = [line.strip() for line in f.read().splitlines() if line.strip() and not line.startswith("#")]
    except OSError:
        lines = []
    for line in lines:
        value = line.split("=", 1)[1] if "=" in line else line
        value = value.strip().strip('"').strip("'")
        if value:
            return value
    raise VisionError("The Claude API key file is missing or empty (claude_api_key_SECRETS.txt in the Secrets folder).")


def _create_within_deadline(anthropic, client, **request):
    """client.beta.messages.create, retried on what's worth retrying (no connection, rate limit, Claude overloaded
    or erroring) like the SDK would, except that all tries together never take longer than CLAUDE_TIMEOUT_SECONDS
    (the SDK's own retries would wait out its timeout up to 3 times). Raises the last error."""
    import httpx
    deadline = time.monotonic() + CLAUDE_TIMEOUT_SECONDS
    for attempt in range(1, MAX_TRIES + 1):
        left = deadline - time.monotonic()
        try:
            return client.beta.messages.create(
                timeout=httpx.Timeout(left, connect=min(CLAUDE_CONNECT_TIMEOUT_SECONDS, left)), **request)
        except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError):
            pause = RETRY_PAUSE_SECONDS * attempt
            if attempt == MAX_TRIES or deadline - time.monotonic() - pause < MIN_TRY_SECONDS:
                raise
            time.sleep(pause)


def _ask(system, image_path, text, schema):
    """One structured-output request about one image; returns the parsed JSON dict. Raises VisionError."""
    try:
        import anthropic
    except ImportError:
        raise VisionError("The anthropic package isn't installed (pip install -r computer_app/requirements.txt).")
    try:
        image_data = Photos.jpeg_base64(image_path)
    except Photos.PhotoError as e:
        raise VisionError(str(e)) from None
    client = anthropic.Anthropic(api_key=_api_key(), max_retries=0)  # retries: _create_within_deadline
    try:
        response = _create_within_deadline(
            anthropic, client,
            model=CLAUDE_MODEL,
            max_tokens=MAX_TOKENS,
            betas=[FALLBACK_BETA],
            system=system,
            output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image_data}},
                {"type": "text", "text": text},
            ]}],
            # re-run a refused request on Anthropic's recommended fallback model (newer than this SDK's params)
            extra_body={"fallbacks": "default"},
        )
    except anthropic.AuthenticationError:
        raise VisionError("The Claude API key was refused. Check claude_api_key_SECRETS.txt.") from None
    except anthropic.PermissionDeniedError:
        raise VisionError("The Claude API key isn't allowed to use this model.") from None
    except anthropic.RateLimitError:
        raise VisionError("Claude's rate limit was hit. It's tried again later.", temporary=True) from None
    except anthropic.BadRequestError as e:
        log(f"Claude request refused: HTTP 400 {getattr(e, 'message', '')}")
        raise VisionError(f"Claude couldn't take the request: {getattr(e, 'message', e)}") from None
    except anthropic.APIStatusError as e:
        temporary = e.status_code >= 500 or e.status_code == 429
        raise VisionError(f"Claude answered with an error (HTTP {e.status_code}).", temporary=temporary) from None
    except anthropic.APIConnectionError:
        raise VisionError("Couldn't reach Claude (offline?).", temporary=True) from None

    if response.stop_reason == "refusal":
        raise VisionError("Claude declined to check this image.")
    if response.stop_reason == "max_tokens":
        raise VisionError("Claude's answer was cut off. Try again.", temporary=True)
    reply = next((block.text for block in response.content if getattr(block, "type", "") == "text"), "")
    try:
        data = json.loads(reply)
    except ValueError:
        raise VisionError("Claude's answer wasn't the expected JSON. Try again.", temporary=True) from None
    if not isinstance(data, dict) or any(key not in data for key in schema["required"]):
        raise VisionError("Claude's answer was missing fields. Try again.", temporary=True)
    log(f"Claude check: {', '.join(f'{k}={v}' for k, v in data.items() if k != 'reason')} "
        f"(model {getattr(response, 'model', CLAUDE_MODEL)})")
    return data


def check_library_photo(path):
    """Verdict(approved, reason, fields). Approved only for a confident "yes, a library"."""
    fields = _ask(LIBRARY_PROMPT, path, "Is this photo taken at a library?", LIBRARY_SCHEMA)
    approved = fields["is_library"] is True and fields["confidence"] == "high"
    reason = fields["reason"].strip()
    if fields["is_library"] is True and not approved:
        reason = f"Claude wasn't sure: {reason} Try a clearer photo (the library's sign outside, or the shelves inside)."
    return Verdict(approved, reason, fields)


def read_treadmill_minutes(path, min_minutes):
    """Verdict(approved, reason, fields): approved when Claude reads at least `min_minutes` on the treadmill
    display's TIME reading. fields["minutes"] is the reading (-1 = unreadable)."""
    fields = _ask(TREADMILL_PROMPT, path, "What does the TIME reading show, in minutes?", TREADMILL_SCHEMA)
    minutes = fields["minutes"] if isinstance(fields["minutes"], int) else -1
    reason = fields["reason"].strip()
    if minutes < 0:
        return Verdict(False, f"Claude couldn't read the treadmill's time: {reason} Try a clearer photo of the "
                              f"display, straight on, without glare.", fields)
    if minutes < min_minutes:
        return Verdict(False, f"The treadmill shows {minutes} minute{'s' if minutes != 1 else ''}; at least "
                              f"{min_minutes} are needed.", fields)
    return Verdict(True, f"The treadmill shows {minutes} minutes.", fields)


def check_subgoal_proof(path, prompt, subgoal_name, start_date, today):
    """Verdict(approved, reason, fields): approved when Claude finds the image proves the subgoal is done, it's
    about this subgoal (by name), Claude is sure, and the image isn't dated before the subgoal was set (or after
    today). `prompt` is the secret system prompt from the goals secrets file (Long_Term_Goals.load_proof_prompt)."""
    if not prompt or not prompt.strip():
        raise VisionError("The prompt for checking subgoal proof is missing (ai_prompt_goal_proof in the goals "
                          "secrets file).")
    fields = _ask(prompt, path, f"Subgoal name: {subgoal_name}\nToday's date: {today.isoformat()}",
                  GOAL_PROOF_SCHEMA)
    reason = fields["reason"].strip()
    if fields["passed"] is not True:
        return Verdict(False, f"Not accepted: Claude didn't find that this image proves the subgoal is done. {reason}",
                       fields)
    if fields["name_match"] is not True:
        return Verdict(False, f"Not accepted: the image is about something other than this subgoal. {reason}", fields)
    if fields["confidence"] != "high":
        return Verdict(False, f"Not accepted: Claude wasn't sure. {reason} Try a clearer image.", fields)
    proof_day = _parse_proof_date(fields["proof_date"])
    if proof_day is not None and proof_day < start_date - timedelta(days=1):
        return Verdict(False, f"Not accepted: the image is dated {proof_day:%m-%d-%Y}, before this subgoal was set.",
                       fields)
    if proof_day is not None and proof_day > today + timedelta(days=1):
        return Verdict(False, f"Not accepted: the image's date ({proof_day:%m-%d-%Y}) is in the future.", fields)
    return Verdict(True, reason, fields)


def _parse_proof_date(text):
    """The proof_date Claude read off the image (MM-DD-YYYY, as the prompt asks; MM/DD/YYYY and YYYY-MM-DD also
    accepted) as a date, or None if it's empty or unreadable (then the date checks are skipped)."""
    text = (text or "").strip()
    for fmt in ("%m-%d-%Y", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    if text:
        log("Claude check: proof_date wasn't a readable date; date checks skipped")
    return None
