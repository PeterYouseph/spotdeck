"""Multi-service music provider registry & implementations for SpotDeck."""

from spotdeck.providers.base import (
    PROVIDER_CAPABILITIES,
    DirectAudioClientBase,
    ProviderCapabilities,
    get_provider_capabilities,
)
from spotdeck.providers.internet_archive import (
    DemoInternetArchiveClient,
    InternetArchiveClient,
)
from spotdeck.providers.jellyfin import (
    DemoJellyfinClient,
    JellyfinClient,
    authenticate_jellyfin,
)
from spotdeck.providers.local_music import DemoLocalMusicClient, LocalMusicClient
from spotdeck.providers.radio_browser import (
    DemoRadioBrowserClient,
    RadioBrowserClient,
)
from spotdeck.providers.subsonic import DemoSubsonicClient, SubsonicClient
from spotdeck.providers.youtube import DemoYouTubeClient, YouTubeClient

__all__ = [
    "PROVIDER_CAPABILITIES",
    "DirectAudioClientBase",
    "ProviderCapabilities",
    "get_provider_capabilities",
    "RadioBrowserClient",
    "DemoRadioBrowserClient",
    "LocalMusicClient",
    "DemoLocalMusicClient",
    "InternetArchiveClient",
    "DemoInternetArchiveClient",
    "YouTubeClient",
    "DemoYouTubeClient",
    "SubsonicClient",
    "DemoSubsonicClient",
    "JellyfinClient",
    "DemoJellyfinClient",
    "authenticate_jellyfin",
]
