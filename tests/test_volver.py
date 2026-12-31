from types import SimpleNamespace as N

import pytest

from iusgraph.robot import Cambios
from iusgraph.volver import recien_vuelto, volver


class Hub:
    """Un Hugging Face de mentira con tres versiones."""

    def __init__(self):
        self.versiones = {"v1": {"a": "1", "b": "1"}, "v2": {"a": "2", "b": "1"}, "v3": {"a": "2", "b": "1", "c": "1"}}
        self.marcas, self.hoy, self.titulo, self.commits = {"antes-de-9": "v1", "antes-de-10": "v2", "v1.0": "v1"}, "v3", "Actualiza", []

    def list_repo_refs(self, repo, repo_type):
        return N(branches=[N(name="main", target_commit=self.hoy)], tags=[N(name=k, target_commit=v) for k, v in self.marcas.items()])

    def list_repo_tree(self, repo, recursive, revision, repo_type):
        return [N(path="carpeta"), *(N(path=p, blob_id=b) for p, b in self.versiones[self.marcas.get(revision, revision)].items())]

    def list_repo_commits(self, repo, repo_type, revision=None):
        return [N(title=self.titulo)]

    def create_tag(self, repo, tag, revision, repo_type, exist_ok):
        self.marcas[tag] = revision

    def create_commit(self, repo, operaciones, commit_message, repo_type, parent_commit):
        assert parent_commit == self.hoy
        self.commits.append([(type(o).__name__, o.path_in_repo) for o in operaciones])
        self.titulo = commit_message


def test_vuelve_a_la_ultima_marca_y_se_puede_deshacer():
    pytest.importorskip("huggingface_hub")
    h = Hub()
    assert volver(h, "r", "anterior") == ("antes-de-10", [], ["c"]) and not h.commits  # sin aplicar no cambia nada
    assert volver(h, "r", "antes-de-9", aplicar=True, marca="antes-de-11") == ("antes-de-9", ["a"], ["c"])
    assert h.commits == [[("CommitOperationCopy", "a"), ("CommitOperationDelete", "c")]] and h.marcas["antes-de-11"] == "v3"
    assert recien_vuelto(h, "r")
    assert Cambios({"relaciones nuevas": ["x"]}).destino() == "solo" and Cambios({"relaciones nuevas": ["x"]}, recien_vuelto=True).destino() == "persona"


def test_sin_marcas_no_hay_a_donde_volver():
    h = Hub()
    h.marcas = {}
    with pytest.raises(SystemExit):
        volver(h, "r", "anterior")
