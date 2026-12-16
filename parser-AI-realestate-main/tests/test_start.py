from start import find_maps


def test_maps_menu_uses_local_pbf_and_enriches_websites(monkeypatch):
    answers = iter(["ME", "1000", "10", "20"])
    calls = []

    monkeypatch.setattr("start.ask", lambda *_args, **_kwargs: next(answers))
    monkeypatch.setattr("start.yes", lambda *_args, **_kwargs: True)
    monkeypatch.setattr("start.run", lambda args: calls.append(args) or True)

    find_maps()

    args = calls[0]
    assert "--maps" in args
    assert "--accept-maps-tos-risk" in args
    assert args[args.index("--postgis-service") + 1] == "geofabrik"
    assert args[args.index("--country") + 1] == "ME"
    assert args[args.index("--max-per-city") + 1] == "20"
    assert "--enrich" in args
    assert args[args.index("--out") + 1].endswith("агентства_google_maps.xlsx")
