"""
 @file
 @brief Project worker: writing .osp files, autosave backups and recovery zips

 The editor hands over a snapshot of the project data; the worker turns it into JSON, makes the paths relative,
 writes the file (to a temporary name first, then moved into place so a crash never leaves half a project) and
 keeps the recovery zips tidy.
"""

import json
import os
import time
import zipfile
from datetime import datetime

THREADS = 4


def write_project(job, file_path, data, path_mode, previous_path):
    """Write `data` (the project dictionary) to `file_path`. Returns the number of bytes written."""
    contents = json.dumps(data, ensure_ascii=False, indent=1)
    if path_mode == "relative":
        from classes.json_data import JsonDataStore
        contents = JsonDataStore().convert_paths_to_relative(file_path, previous_path, contents)
    temporary = file_path + ".saving"
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(contents)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, file_path)
    return len(contents)


def recovery_zip(job, file_path, recovery_dir, max_files):
    """Zip the project as it is on disk into the recovery folder, then trim old zips (70% from today, the rest
    from earlier days). `max_files` is the setting "recovery-limit"."""
    if not os.path.exists(file_path):
        return None
    daily_limit = int(max_files * 0.7)
    historical_limit = max_files - daily_limit
    folder, name = os.path.split(file_path)
    stem = os.path.splitext(name)[0]
    os.makedirs(recovery_dir, exist_ok=True)
    target = os.path.join(recovery_dir, "%d-%s.zip" % (int(time.time()), stem))
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(file_path, name)
    files = sorted(((f, os.path.getmtime(os.path.join(recovery_dir, f))) for f in os.listdir(recovery_dir)
                    if f.endswith(".zip") or f.endswith(".osp")), key=lambda x: x[1], reverse=True)
    mine = [(f, m) for f, m in files if "-%s" % stem in f]
    daily, days, keep = [], set(), set()
    now = datetime.now()
    for f, mtime in mine:
        day = datetime.fromtimestamp(mtime)
        if day.date() == now.date() and len(daily) < daily_limit:
            daily.append(f)
            keep.add(f)
        elif day.date() < now.date() and len(days) < historical_limit and day.date() not in days:
            days.add(day.date())
            keep.add(f)
    for f, _m in mine:
        if f not in keep:
            try:
                os.unlink(os.path.join(recovery_dir, f))
            except OSError:
                pass
    return target


HANDLERS = {"write_project": write_project, "recovery_zip": recovery_zip}
