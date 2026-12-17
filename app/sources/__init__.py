from app.sources.base import SourceError
from app.sources.open_sources import (ArchiveSource, AudiusSource, DeezerSource,
                                      ITunesSource, JamendoSource)
from app.sources.ytdlp_sources import SoundCloudSource, YouTubeSource, YTMusicSource

SOURCES = {}
for _src in (YouTubeSource(), YTMusicSource(), SoundCloudSource(), AudiusSource(),
             JamendoSource(), ArchiveSource(), DeezerSource(), ITunesSource()):
    SOURCES[_src.id] = _src

__all__ = ["SOURCES", "SourceError"]
