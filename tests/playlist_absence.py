"""Exercise both playlist writers with the real client's absence checks and offline replies."""

from urllib.parse import urlsplit

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError, _http_error


def absence_replies(monkeypatch, plex, key, direct, lost):
    seen = []

    def transport(method, url, *_args):
        assert method == "GET"
        path = urlsplit(url).path
        seen.append(path)
        if path == f"/playlists/{key}":
            if direct == "404":
                raise _http_error(404)
            return b'{"MediaContainer":{"size":0}}'
        assert path == "/playlists"
        return b'{"MediaContainer":{"size":0,"Metadata":[]}}'

    proof = PlexClient("https://plex.example.test", transport=transport)
    monkeypatch.setattr(plex, "playlist_gone", proof.playlist_gone)
    monkeypatch.setattr(plex, "playlist_exists", proof.playlist_exists)
    if lost:
        delete = plex.delete_static_audio_playlist

        def no_reply(item):
            delete(item)
            raise PlexIntegrationError("Lost delete reply")

        monkeypatch.setattr(plex, "delete_static_audio_playlist", no_reply)
    return seen
