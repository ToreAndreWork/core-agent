"""Create social posts using a local location catalog and an injected LLM.

Tasks are dictionaries. Supported platforms are instagram and facebook;
content_type is a nonempty editorial direction. The LLM plans queries, selects
one search hit and optionally an image by ID, then writes plain-text captions.
Only the handler attaches media and citations. No relevant hits means no posts.
"""

import json
import re
from copy import deepcopy
from pathlib import Path


PLATFORMS = ("instagram", "facebook")
WORKFLOW = ["plan", "search", "evaluate", "write"]
MAX_SEARCH_HITS = 20


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def validate_parameters(parameters):
    if not isinstance(parameters, dict):
        raise ValueError("parameters must be an object")
    if parameters.keys() - {"platforms", "content_type"}:
        raise ValueError("unknown content creator parameter")
    platforms = parameters.get("platforms", list(PLATFORMS))
    if (not isinstance(platforms, list) or not platforms
            or any(p not in PLATFORMS for p in platforms)
            or len(set(platforms)) != len(platforms)):
        raise ValueError("platforms must list distinct supported platform names")
    if not _text(parameters.get("content_type", "informative")):
        raise ValueError("content_type must be nonempty text")


def _words(text):
    return set(re.findall(r"\w+", text.casefold()))


def _search(locations, queries):
    terms = _words(" ".join(queries))
    hits = []
    for location in locations:
        searchable = [location["name"], location["description"]]
        searchable.extend(location.get("keywords", []))
        searchable.extend(i["description"] for i in location["images"])
        score = len(terms & _words(" ".join(searchable)))
        if score:
            hits.append((score, location))
    hits.sort(key=lambda hit: -hit[0])
    return [location for _, location in hits[:MAX_SEARCH_HITS]]


def _model_location(location):
    return {"id": location["id"], "name": location["name"],
            "description": location["description"],
            "images": [{"id": image["id"], "description": image["description"]}
                       for image in location["images"]]}


def _resolve_selection(choice, hits):
    if "location_id" not in choice:
        raise ValueError("evaluation must specify location_id or null")
    if choice["location_id"] is None and choice.get("image_id") is None:
        return None
    location = next((h for h in hits if h["id"] == choice["location_id"]), None)
    if location is None:
        raise ValueError("selected location was not a search hit")
    image = None
    if choice.get("image_id") is not None:
        image = next((i for i in location["images"] if i["id"] == choice["image_id"]), None)
        if image is None or not all(_text(image.get(k)) for k in ("description", "url", "source")):
            raise ValueError("selected image must belong to the location and have a citation")
    return {"location_id": location["id"], "name": location["name"],
            "description": location["description"], "source": location["source"], "image": image}


def make_job(llm, catalog_path):
    locations = json.loads(Path(catalog_path).read_text(encoding="utf-8"))["locations"]

    def handler(task, record_step):
        params = task.get("parameters", {})
        validate_parameters(params)
        platforms = params.get("platforms", list(PLATFORMS))
        context = {
            "job_type": "content-creator",
            "task": {"prompt": task["prompt"],
                     "parameters": {"platforms": platforms,
                                    "content_type": params.get("content_type", "informative")},
                     "data": task.get("data", {})},
            "workflow": WORKFLOW,
            "previous_steps": [],
        }

        def ask(step, instruction):
            context["current_step"] = step
            reply = llm(instruction, deepcopy(context))
            if not isinstance(reply, dict):
                raise ValueError("LLM response must be an object")
            return reply

        def finish(name, result, model_result=None):
            context["previous_steps"].append(
                {"step": name, "result": deepcopy(result if model_result is None else model_result)})
            record_step(name, deepcopy(result))

        queries = ask("plan", 'Plan keyword searches for the task. Return {"queries": ["..."]}. '
                      "queries must be a nonempty array of keyword strings, not tool calls.").get("queries")
        if not isinstance(queries, list) or not queries or not all(map(_text, queries)):
            raise ValueError("plan must contain nonempty search queries")
        finish("plan", {"queries": queries})
        hits = _search(locations, queries)
        finish("search", {"locations": hits},
               {"locations": [_model_location(location) for location in hits]})

        selection = None
        if hits:
            choice = ask("evaluate",
                "Evaluate the search hits against the prompt. Select the best location "
                "and, by its description, a relevant image from that location. Return "
                '{"location_id": "...", "image_id": "..."}; use null for no suitable image. '
                "If no hit satisfies the prompt, return null for both IDs. A keyword overlap "
                "alone is not evidence that a place meets the requested criteria."
            )
            selection = _resolve_selection(choice, hits)
        model_selection = None if selection is None else {
            "location_id": selection["location_id"], "name": selection["name"],
            "description": selection["description"],
            "image_id": selection["image"]["id"] if selection["image"] else None,
        }
        finish("evaluate", {"selection": selection}, {"selection": model_selection})

        posts = []
        if selection:
            captions = ask("write",
                "Write one plain-text caption per requested platform, using only the evaluated "
                "location facts and respecting content_type. Use a short visual hook for "
                "Instagram and conversational context for Facebook. No links, images or markup. "
                'Return {"captions": {"<platform>": "<caption>"}}.'
            ).get("captions")
            if not isinstance(captions, dict) or set(captions) != set(platforms):
                raise ValueError("write must return a caption for each requested platform")
            for platform in platforms:
                caption = captions[platform]
                if not _text(caption) or re.search(r"https?://|data:|!\[|<img\b", caption, re.I):
                    raise ValueError("expected a plain-text caption without media or links")
                posts.append({"platform": platform, "caption": caption.strip(),
                              "location_id": selection["location_id"], "source": selection["source"],
                              "image": deepcopy(selection["image"])})
        result = {"posts": posts}
        finish("write", result)
        return result

    return handler
