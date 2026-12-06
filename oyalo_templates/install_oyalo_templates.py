"""Merge oyalo_templates.json into the editor's saved templates. Close the editor first."""
import json, os, shutil, sys
here = os.path.dirname(os.path.abspath(__file__))
target = os.path.expanduser(r"~\.openshot_qt\thumbnail_templates.json")
new = json.load(open(os.path.join(here, "oyalo_templates.json"), encoding="utf-8"))
data = json.load(open(target, encoding="utf-8"))
shutil.copyfile(target, target + ".before-oyalo")
data["canvas"] = [e for e in data["canvas"] if not e.get("name", "").startswith("Oyalo ")]
import uuid
for e in new:
    data["canvas"].append(dict(e, id=uuid.uuid4().hex[:10]))
json.dump(data, open(target, "w", encoding="utf-8"))
print("installed", len(new), "templates; backup at", target + ".before-oyalo")
