"""
 @file
 @brief Captions worker: speech to text (ffmpeg's whisper filter) away from the editor
"""

THREADS = 2


def transcribe(job, source, model, language, start, length):
    """[(start, end, text)] spoken in the range, or None when ffmpeg or the speech model is missing."""
    from classes import audio_tools
    return audio_tools.transcribe_here(source, model, language, start, length)


HANDLERS = {"transcribe": transcribe}
