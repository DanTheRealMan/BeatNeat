from beatneat.ui import tool_adapters_duplicates


def test_the_old_duplicate_page_is_not_shipped():
    assert not hasattr(tool_adapters_duplicates, "DuplicateCopiesTool")
    assert callable(tool_adapters_duplicates.playlist_repair_preview)
    assert callable(tool_adapters_duplicates.broken_albums_outcome)
