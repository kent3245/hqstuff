"""Read a YAML config file that lists quizzes to split, or quizzes to combine."""

from pathlib import Path

import yaml


class UniqueKeyLoader(yaml.SafeLoader):
    """Reject repeated keys, which usually mean a forgotten dash between two entries."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            if key in seen:
                raise ValueError(
                    f"Line {key_node.start_mark.line + 1}: {key!r} appears twice in one entry. "
                    "Start each entry with a dash"
                )
            seen.add(key)
        return super().construct_mapping(node, deep)


def check_keys(entry, allowed, where):
    unknown = set(entry) - set(allowed)
    if unknown:
        raise ValueError(
            f"{where}: unknown setting {', '.join(sorted(map(str, unknown)))}. "
            f"Use {', '.join(allowed)}"
        )


def check_number(value, name, where, *, least):
    if not isinstance(value, int) or isinstance(value, bool) or value < least:
        raise ValueError(f"{where}: {name} must be a whole number of at least {least}")
    return value


def check_window(value, where="--window"):
    """Return None when the sliding window is off."""
    if value is None or value is False:
        return None
    return check_number(value, "sliding_window", where, least=2)


def read_split(entry, where):
    if not isinstance(entry, dict):
        raise ValueError(f"{where}: give a link and per_quiz")
    check_keys(entry, ("link", "per_quiz", "sliding_window", "make_parts"), where)
    if not isinstance(entry.get("link"), str):
        raise ValueError(f"{where}: link is missing")
    make_parts = entry.get("make_parts", True)
    if not isinstance(make_parts, bool):
        raise ValueError(f"{where}: make_parts must be true or false")
    window = check_window(entry.get("sliding_window"), where)
    if not make_parts and not window:
        raise ValueError(f"{where}: make_parts is false and there is no sliding_window, so nothing to make")
    return {
        "link": entry["link"],
        "per_quiz": check_number(entry.get("per_quiz"), "per_quiz", where, least=1),
        "sliding_window": window,
        "make_parts": make_parts,
    }


def read_combine(entry, where):
    if isinstance(entry, list):
        entry = {"links": entry}
    if not isinstance(entry, dict):
        raise ValueError(f"{where}: give a list of links")
    check_keys(entry, ("links", "title", "sliding_window"), where)
    links = entry.get("links")
    if not isinstance(links, list) or len(links) < 2 or not all(isinstance(link, str) for link in links):
        raise ValueError(f"{where}: give a list of at least two links")
    title = entry.get("title")
    if title is not None and (not isinstance(title, str) or not title.strip()):
        raise ValueError(f"{where}: title must be text")
    return {"links": links, "title": title, "sliding_window": check_window(entry.get("sliding_window"), where)}


def read_config(path):
    """Return the checked split and combine entries."""
    try:
        config = yaml.load(Path(path).read_text(encoding="utf-8-sig"), Loader=UniqueKeyLoader)
    except yaml.YAMLError as error:
        raise ValueError(f"{path} is not valid YAML: {error}") from error
    if not isinstance(config, dict):
        raise ValueError(f"{path} needs a split or combine section")
    check_keys(config, ("split", "combine"), str(path))
    if len(config) > 1:
        raise ValueError(f"{path} has both split and combine. Put them in separate files")
    result = {}
    for section, read in (("split", read_split), ("combine", read_combine)):
        entries = config.get(section) or []
        if not isinstance(entries, list):
            raise ValueError(f"{section}: start each entry with a dash")
        result[section] = [
            read(entry, f"{section} entry {number}") for number, entry in enumerate(entries, 1)
        ]
    if not result["split"] and not result["combine"]:
        raise ValueError(f"{path} has no entries yet. Add at least one that starts with a dash")
    return result
