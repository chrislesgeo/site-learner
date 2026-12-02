"""Load a site directory: `<dir>/site.json` + `<dir>/skills/*.json`.

Real sites live in `sites/<domain>/`; fixture sites in `fixtures/sites/<name>/`
(their `domain` is `<name>.fixture.test`, mapped to the local server's URL by
whoever runs them).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from brain.skills.schema import Site, Skill, load_site, load_skill


@dataclass
class SiteLibrary:
    path: Path
    site: Site
    skills: dict[str, Skill]

    def skill(self, skill_id: str) -> Skill:
        try:
            return self.skills[skill_id]
        except KeyError:
            raise KeyError(f"no skill {skill_id!r} for {self.site.domain}") from None


def load_library(site_dir: Path) -> SiteLibrary:
    site = load_site(site_dir / "site.json")
    skills = {}
    for f in sorted((site_dir / "skills").glob("*.json")):
        s = load_skill(f)
        if s.id != f.stem:
            raise ValueError(f"{f}: skill id {s.id!r} does not match the file name")
        skills[s.id] = s
    return SiteLibrary(site_dir, site, skills)
