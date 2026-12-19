import hashlib
import os
import shutil
from datetime import timedelta

import Photos
from Config import PHOTO_CHECK_FUTURE_SLACK_MINUTES
from Work_Goals import day_label, hour_label

'''
every way a proof photo comes in (v2.0), each judged differently. A feature that takes photo proof (Photo_Checks.py,
the wake-up alarm through it, later exercise) turns what it got into a Photo here, then puts its own rules on top
(periods, deadlines, the alarm's window).

  - GUI (from_file): a file picked on this computer. JPEG only, with its EXIF date: that's when it was taken. A date
    in the future (past PHOTO_CHECK_FUTURE_SLACK_MINUTES) or no date at all is refused. Fingerprint: SHA-256 of the file.
  - DISCORD (from_discord): a photo DMed to the bot. Discord strips every photo's EXIF (tested 12/17 with an iPhone
    JPEG: nothing left, not even the date), so the time Discord got the message is when it was taken. That's a known,
    accepted weakness: an old photo from the camera roll that was never sent passes as new. Any image Pillow opens
    (Discord's phone apps send JPEGs). Fingerprint: SHA-256 of the bytes; Discord re-saves a photo the same way every
    time (tested 12/17: the same photo sent twice came back byte for byte the same), so sending one twice is caught.
    It's opened only when it's saved (save_copy), so the feature's own rules (too early, too late) come first.

The fingerprints of every way in share one pool (Photo_Checks.used_hashes): a photo counts once. A file sent in the
GUI and the same photo sent on Discord have different bytes, so they don't match (accepted too).
'''

GUI, DISCORD = "gui", "discord"


class Photo:
    """A proof photo as it came in: source (GUI / DISCORD), taken (when it counts as taken), arrived (when it was sent:
    the GUI's click, Discord's message time), digest (SHA-256), source_id (Discord's attachment id; None for the GUI)."""

    def __init__(self, source, taken, arrived, digest, path=None, data=None, source_id=None):
        self.source, self.taken, self.arrived, self.digest = source, taken, arrived, digest
        self.path, self.data, self.source_id = path, data, source_id

    @property
    def by_dm(self):
        return self.source == DISCORD


NO_DATE_TEXT = ("This photo has no record of when it was taken (its EXIF date). Send the original photo from your "
                "phone: screenshots, edited photos and copies saved from messaging apps lose that record.")


def from_file(path, now):
    """A photo file picked in the GUI at `now`. Raises Photos.PhotoError (not a JPEG, no EXIF date, a date in the
    future, unreadable)."""
    image = Photos.open_jpeg(path)
    try:
        taken = Photos.datetime_taken(path, image)
    finally:
        image.close()
    if taken is None:
        raise Photos.PhotoError(NO_DATE_TEXT)
    if taken > now + timedelta(minutes=PHOTO_CHECK_FUTURE_SLACK_MINUTES):
        raise Photos.PhotoError(f"This photo's date ({day_label(taken.date())} {hour_label(taken.hour, taken.minute)}) "
                                f"is in the future. Check the date and time on your phone and on this PC.")
    return Photo(GUI, taken, now, Photos.file_hash(path), path=path)


def from_discord(data, sent_at, source_id):
    """A photo DMed to the bot: `data` its bytes, sent_at Discord's time for the message, source_id the attachment's
    id. Never raises: whether it's really a photo is found out by save_copy."""
    return Photo(DISCORD, sent_at, sent_at, hashlib.sha256(data).hexdigest(), data=data, source_id=source_id)


def save_copy(photo, path):
    """Save the photo at `path` (for Claude, and to retry later). Raises Photos.PhotoError, with nothing left behind,
    if it can't be saved or (a DM) isn't an image."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        if photo.data is not None:
            with open(path, "wb") as f:
                f.write(photo.data)
        else:
            shutil.copy2(photo.path, path)
    except OSError as e:
        _remove(path)
        raise Photos.PhotoError(f"Couldn't read the photo ({type(e).__name__}).") from None
    if photo.by_dm:
        try:
            Photos.open_image(path).close()
        except Photos.PhotoError:
            _remove(path)
            raise Photos.PhotoError(f"That file can't be opened as a photo. {Photos.IPHONE_HINT}") from None


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
