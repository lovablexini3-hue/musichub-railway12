from app.sources.base import SourceError
from app.sources.open_sources import ArchiveSource, AudiusSource
from app.sources.ytdlp_sources import SoundCloudSource, YouTubeSource, YTMusicSource

# El orden es la prioridad: la búsqueda "all" mezcla en este orden y /api/song prueba en este orden.
SOURCES = {}
for _src in (YouTubeSource(), YTMusicSource(), SoundCloudSource(), AudiusSource(), ArchiveSource()):
    SOURCES[_src.id] = _src

__all__ = ["SOURCES", "SourceError"]
