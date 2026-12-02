import unittest
from unittest.mock import Mock

from stream_api import Studio, platform_tags, validate_fields


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.auth = Mock()
        self.auth.session.return_value = ("test-token", "test-client")
        self.http = Mock()
        self.studio = Studio(self.auth, self.http)

    def test_youtube_existing_broadcasts_including_ambiguous_and_pagination(self):
        self.http.side_effect = [
            {"items": [], "nextPageToken": "page2"},
            {"items": [{"id": "a", "snippet": {"title": "Tonight"},
                        "status": {"lifeCycleStatus": "ready"}}]},
            {"items": [{"id": "b", "snippet": {"title": "Already started"},
                        "status": {"lifeCycleStatus": "live"}}]},
        ]
        rows = self.studio.broadcasts()
        self.assertEqual([row[0] for row in rows], ["a", "b"])
        calls = self.http.call_args_list
        self.assertEqual([c.kwargs["params"]["broadcastStatus"] for c in calls],
                         ["upcoming", "upcoming", "active"])
        self.assertEqual(calls[1].kwargs["params"]["pageToken"], "page2")
        for call in calls:
            self.assertNotIn("mine", call.kwargs["params"])
            self.assertEqual(call.args[0], "GET")

    def test_youtube_preserves_other_writable_snippet_fields_and_blank_template(self):
        self.http.side_effect = [
            {"items": [{"etag": "abc", "snippet": {"title": "old", "description": "links",
                        "tags": ["old tag"], "categoryId": "22", "defaultLanguage": "ru",
                        "thumbnails": {}, "channelId": "private", "liveBroadcastContent": "upcoming"}}]},
            {"id": "video-1"}]
        self.studio.publish("youtube", "Новый эфир", "", [], "video-1")
        call = self.http.call_args_list[-1]
        self.assertEqual(call.args[0], "PUT")
        self.assertEqual(call.kwargs["body"], {
            "id": "video-1", "snippet": {"title": "Новый эфир", "description": "links",
            "tags": ["old tag"], "categoryId": "20", "defaultLanguage": "ru"}})

    def test_completed_video_never_updated_even_if_previously_chosen(self):
        self.http.return_value = {"items": [{"snippet": {"liveBroadcastContent": "none"}}]}
        with self.assertRaises(ValueError):
            self.studio.publish("youtube", "tonight", "", [], "old")
        self.assertEqual(self.http.call_count, 1)

    def test_youtube_does_not_select_an_unconfigured_draft(self):
        self.http.side_effect = [{"items": [{"id": "draft", "snippet": {"title": "Draft"},
                                             "status": {"lifeCycleStatus": "created"}}]}, {"items": []}]
        self.assertEqual(self.studio.broadcasts(), [])

    def test_twitch_updates_authenticated_user_and_converts_tags(self):
        self.http.side_effect = [{"data": [{"id": "user1"}]}, {}]
        self.studio.publish("twitch", "Стрим", "", ["на русском", "RPG"], "42")
        call = self.http.call_args_list[-1]
        self.assertEqual(call.args[0], "PATCH")
        self.assertEqual(call.kwargs["params"], {"broadcaster_id": "user1"})
        self.assertEqual(call.kwargs["body"],
                         {"game_id": "42", "title": "Стрим", "tags": ["нарусском", "RPG"]})

    def test_kick_omits_empty_tags_and_writes_numeric_category(self):
        self.studio.publish("kick", "Стрим", "", [], "18")
        self.assertEqual(self.http.call_args.kwargs["body"], {"stream_title": "Стрим", "category_id": 18})

    def test_search_uses_current_kick_endpoint_and_twitch_categories(self):
        self.http.return_value = {"data": [{"id": 12, "name": "Elite Dangerous"}]}
        for p, url, params in [
            ("kick", "https://api.kick.com/public/v2/categories", {"name": "Elite", "limit": 50}),
            ("twitch", "https://api.twitch.tv/helix/search/categories", {"query": "Elite", "first": 100})
        ]:
            self.assertEqual(self.studio.categories(p, " Elite "), [("12", "Elite Dangerous")])
            self.assertEqual(self.http.call_args.args, ("GET", url))
            self.assertEqual(self.http.call_args.kwargs["params"], params)

    def test_youtube_sets_description_and_tags_on_the_chosen_video(self):
        self.http.side_effect = [
            {"items": [{"etag": "abc", "snippet": {"liveBroadcastContent": "live", "categoryId": "20"}}]},
            {"id": "v2"}]
        self.studio.publish("youtube", "Эфир", "Мои ссылки", ["На русском"], "v2")
        change = self.http.call_args.kwargs
        self.assertEqual(change["headers"]["If-Match"], '"abc"')
        self.assertEqual(change["body"], {"id": "v2", "snippet": {"categoryId": "20",
                         "title": "Эфир", "description": "Мои ссылки", "tags": ["На русском"]}})

    def test_tag_validation_and_per_platform_fields(self):
        self.assertEqual(platform_tags("twitch", ["ко оп", "КООП"]), ["кооп"])
        self.assertEqual(platform_tags("youtube", ["ко оп"]), ["ко оп"])
        with self.assertRaises(ValueError):
            validate_fields("twitch", "title", "", ["!!!"])
        with self.assertRaises(ValueError):
            validate_fields("youtube", "я" * 101, "", [])
        with self.assertRaises(ValueError):
            validate_fields("kick", "title", "", list(map(str, range(11))))


if __name__ == "__main__":
    unittest.main()
