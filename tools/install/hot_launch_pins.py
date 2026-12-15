#!/usr/bin/env python3
import copy
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hot_swap import ID, SCHEMA, VERSION, matches
from install import require, shape

KINDS = ('kernel', 'skills', 'driver', 'market-item')


class LaunchPins:
    def __init__(self, record, paths):
        self._record = record
        self._paths = paths

    @property
    def record(self):
        return copy.deepcopy(self._record)

    def path(self, kind, id):
        require((kind, id) in self._paths, 'component not pinned')
        return self._paths[(kind, id)]


def snapshot(components):
    rows, paths = [], {}
    for component in components:
        shape(component, 'kind id version path')
        kind, id, version, path = (component[k] for k in ('kind', 'id', 'version', 'path'))
        require(kind in KINDS and matches(ID, id) and matches(VERSION, version), 'invalid component')
        require(isinstance(path, str) and Path(path).is_absolute(), 'build path must be absolute')
        require((kind, id) not in paths, 'duplicate component')
        paths[(kind, id)] = path
        rows.append(dict(kind=kind, id=id, version=version))
    require(rows, 'no components')
    record = dict(schema=SCHEMA, record='launch-pins', resolution='at-start', components=rows)
    return LaunchPins(record, paths)
