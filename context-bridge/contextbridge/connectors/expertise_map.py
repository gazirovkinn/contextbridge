"""Expertise-map connector: reads `graph.json` ({nodes[{id,label,type,level,...}], edges[{s,p,o}]}) and, when present,
`evaluations.json` of the owner's expertise-map project (format only; demo data is fictional).

- Skill -> one `wrote` Evidence (the owner's own record) with level, band and knowledge points in meta;
  a Skill is only evidence if at least one of its knowledge points or sources has recorded contents.
- Source with recorded contents -> `asked` Evidence (material the owner learned from), linked to its skills.
- A Source without contents is NOT evidence (the expertise map's own rule) and is skipped.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from .base import Evidence, make_evidence


class ExpertiseMapConnector:
    name = "expertise_map"

    def collect(self, source: str, **opts) -> list[Evidence]:
        p = Path(source)
        graph_path = p / "graph.json" if p.is_dir() else p
        eval_path = graph_path.parent / "evaluations.json"
        graph = json.loads(graph_path.read_text("utf-8"))
        evals = json.loads(eval_path.read_text("utf-8")) if eval_path.exists() else {}
        return self.from_graph(graph, evals, locator_base=f"{graph_path.parent.name}/{graph_path.name}")

    def from_graph(self, graph: dict, evals: dict | None = None, locator_base: str = "graph.json") -> list[Evidence]:
        evals = evals or {}
        nodes = {n["id"]: n for n in graph.get("nodes", [])}
        out_edges = defaultdict(list)
        for e in graph.get("edges", []):
            out_edges[e.get("s")].append((e.get("p"), e.get("o")))
        field_of = {}
        for s, lst in out_edges.items():
            for p, o in lst:
                if p == "hasSkill" and nodes.get(s, {}).get("type") == "Field":
                    field_of[o] = nodes[s].get("label")
        default_date = (graph.get("generated_at") or "")[:10] or None

        def has_contents(node: dict) -> bool:
            if node.get("type") == "Source":
                return bool(node.get("contents"))
            if node.get("type") == "KnowledgePoint":
                return bool((node.get("data") or {}).get("contents"))
            return False

        out: list[Evidence] = []
        source_skills = defaultdict(list)
        for sid in sorted(k for k, n in nodes.items() if n.get("type") == "Skill"):
            skill = nodes[sid]
            kps = [nodes[o] for p, o in out_edges[sid] if p == "hasKP" and o in nodes]
            srcs = [o for p, o in out_edges[sid] if p == "source"]
            for kp in kps:
                srcs += [o for p, o in out_edges[kp["id"]] if p == "learnedFrom"]
                srcs += list((kp.get("data") or {}).get("learnedFrom") or [])
            srcs = [s for s in dict.fromkeys(srcs) if s in nodes]
            usable_srcs = [s for s in srcs if has_contents(nodes[s])]
            usable_kps = [k for k in kps if has_contents(k)]
            for s in srcs:
                source_skills[s].append(skill.get("label", sid))
            if not usable_kps and not usable_srcs:
                continue                       # nothing recorded that can count as evidence
            tools = [o for p, o in out_edges[sid] if p == "hasTool"]
            ev = (evals.get(sid) or {}).get("result") or {}
            lines = [f"Skill: {skill.get('label', sid)}."]
            if skill.get("description"):
                lines.append(str(skill["description"]))
            if usable_kps:
                lines.append("Knowledge points: " + "; ".join(
                    f"{k['label']} ({', '.join((k.get('data') or {}).get('contents') or [])})" for k in usable_kps) + ".")
            if tools:
                lines.append("Tools: " + ", ".join(tools) + ".")
            date = ((evals.get(sid) or {}).get("evaluated_at") or "")[:10] or default_date
            meta = {"skill": skill.get("label", sid), "skill_id": sid, "level": skill.get("level"),
                    "level_source": skill.get("level_source"), "band": ev.get("band"),
                    "gaps": list(ev.get("gaps") or []), "field": field_of.get(sid),
                    "knowledge_points": [k["label"] for k in usable_kps], "sources": usable_srcs,
                    "skipped_sources_without_contents": [s for s in srcs if s not in usable_srcs]}
            out.append(make_evidence("expertise_map", "wrote", f"{locator_base}#Skill:{sid}", skill.get("label", sid),
                                     " ".join(lines), date, False, meta))
        for s in sorted(source_skills):
            node = nodes[s]
            if not has_contents(node):
                continue                       # a source without contents is not evidence
            text = f"{node.get('label', s)} ({node.get('kind', 'source')}): " + ", ".join(node["contents"]) + "."
            meta = {"source_kind": node.get("kind"), "skills": sorted(set(source_skills[s]))}
            out.append(make_evidence("expertise_map", "asked", f"{locator_base}#Source:{s}", node.get("label", s),
                                     text, default_date, False, meta))
        return out
