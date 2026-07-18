"""Entity: an id + a dict of components, nothing else. No inheritance, no methods on data."""

from dataclasses import dataclass, field
from itertools import count

_id_counter = count()


@dataclass
class Entity:
    id: int = field(default_factory=lambda: next(_id_counter))
    components: dict = field(default_factory=dict)

    def get(self, comp_type):
        return self.components.get(comp_type)

    def add(self, component):
        self.components[type(component)] = component
        return self

    def has(self, *comp_types):
        return all(t in self.components for t in comp_types)
