import json
import unittest
from pathlib import Path
from unittest.mock import Mock

from jobs.content_creator import MAX_SEARCH_HITS, _search, make_job, validate_parameters


CATALOG = Path(__file__).resolve().parents[1] / "data" / "locations.json"


class ContentCreatorTests(unittest.TestCase):
    def setUp(self):
        self.llm = Mock()
        self.run_job = make_job(self.llm, CATALOG)
        self.steps = {}
        self.task = {"prompt": "Introduce an iron landmark", "data": {"city": "Paris"}}
        self.plan = {"queries": ["Paris"]}
        self.choice = {"location_id": "eiffel-tower", "image_id": "tower-view"}

    def run_task(self, *answers):
        self.llm.side_effect = answers
        return self.run_job(self.task, self.steps.__setitem__)

    def test_pipeline(self):
        captions = {"instagram": "Iron lace in Paris.", "facebook": "Which Paris landmark do you recognize?"}
        result = self.run_task(self.plan, self.choice, {"captions": captions, "image": "untrusted"})
        self.assertEqual(list(self.steps), ["plan", "search", "evaluate", "write"])
        plan_call, eval_call, write_call = self.llm.call_args_list
        self.assertIn("queries", plan_call.args[0])
        self.assertEqual(plan_call.args[1]["task"]["data"], self.task["data"])
        self.assertEqual(plan_call.args[1]["task"]["parameters"]["content_type"], "informative")
        self.assertEqual(plan_call.args[1]["previous_steps"], [])
        for call, step in zip(self.llm.call_args_list, ["plan", "evaluate", "write"]):
            self.assertEqual(call.args[1]["current_step"], step)
            self.assertEqual(call.args[1]["workflow"], ["plan", "search", "evaluate", "write"])
        history = eval_call.args[1]["previous_steps"]
        self.assertEqual([item["step"] for item in history], ["plan", "search"])
        self.assertEqual(history[0]["result"], self.plan)
        hit = history[1]["result"]["locations"][0]
        self.assertEqual(hit["id"], "eiffel-tower")
        self.assertEqual(set(hit["images"][0]), {"id", "description"})
        self.assertNotIn("source", hit)
        self.assertEqual(write_call.args[1]["previous_steps"][:2], history)
        self.assertEqual(write_call.args[1]["previous_steps"][2]["result"]["selection"]["image_id"],
                         "tower-view")
        self.assertEqual([p["platform"] for p in result["posts"]], list(captions))
        location = json.loads(CATALOG.read_text())["locations"][0]
        for post in result["posts"]:
            self.assertEqual(post["caption"], captions[post["platform"]])
            self.assertEqual(post["image"], location["images"][0])
            self.assertEqual(post["source"], location["source"])
        self.assertEqual(result, self.steps["write"])

    def test_search_caps_model_candidates(self):
        locations = [{"id": str(i), "name": "Paris", "description": "", "images": []}
                     for i in range(MAX_SEARCH_HITS + 1)]
        self.assertEqual(len(_search(locations, ["Paris"])), MAX_SEARCH_HITS)

    def test_single_platform_without_image(self):
        self.task["parameters"] = {"platforms": ["facebook"], "content_type": "promotional"}
        result = self.run_task(self.plan, dict(self.choice, image_id=None),
                               {"captions": {"facebook": "Discover the Eiffel Tower."}})
        self.assertEqual(len(result["posts"]), 1)
        self.assertIsNone(result["posts"][0]["image"])

    def test_no_hits(self):
        self.assertEqual(self.run_task({"queries": ["Atlantis"]}), {"posts": []})
        self.assertEqual(list(self.steps), ["plan", "search", "evaluate", "write"])

    def test_loose_match_rejected_without_writing(self):
        self.task["prompt"] = "Find a public library"
        result = self.run_task({"queries": ["public library"]}, {"location_id": None, "image_id": None})
        self.assertTrue(self.steps["search"]["locations"])
        self.assertIsNone(self.steps["evaluate"]["selection"])
        self.assertEqual(self.steps["write"], result)
        self.assertEqual(result, {"posts": []})
        self.assertEqual(self.llm.call_count, 2)

    def test_beaches_plural_returns_cited_mock_beach(self):
        self.task.update(prompt="Create posts about public beaches", data={})
        captions = {"instagram": "Picture Shell Cove.", "facebook": "Explore this fictional public beach."}
        result = self.run_task({"queries": ["beaches"]},
                               {"location_id": "shell-cove", "image_id": "shoreline-illustration"},
                               {"captions": captions})
        self.assertEqual(len(result["posts"]), 2)
        for post in result["posts"]:
            self.assertEqual(post["location_id"], "shell-cove")
            self.assertEqual(post["image"]["source"], "data/locations.json#/locations/2/images/0")

    def test_rejects_ungrounded_selection(self):
        for change in ({"location_id": "taj-mahal"}, {"image_id": "mausoleum-view"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.run_task(self.plan, dict(self.choice, **change))

    def test_invalid_model_results(self):
        for replies in (({"queries": "Paris"},), (self.plan, self.choice, {"captions": {}}),
                        (self.plan, self.choice, {"captions": {"instagram": "![x](bad)", "facebook": "ok"}})):
            with self.subTest(replies=replies), self.assertRaises(ValueError):
                self.run_task(*replies)

    def test_invalid_parameters(self):
        for params in (None, [], {"platforms": "instagram"}, {"platforms": []},
                       {"platforms": ["blog"]}, {"platforms": ["facebook"] * 2},
                       {"content_type": " "}, {"unknown": True}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                validate_parameters(params)
        self.task["parameters"] = {"platforms": []}
        with self.assertRaises(ValueError):
            self.run_task()
        self.llm.assert_not_called()
