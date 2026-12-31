from types import SimpleNamespace as N

import pytest

from iusgraph.robot import Cambios
from iusgraph.volver import PUBLICA, recien_vuelto, volver


class Hub:
    """Un Hugging Face de mentira con dos publicaciones; la segunda se hizo en dos commits."""

    def __init__(self):
        self.versiones = {"v1": {"a": "1", "b": "1"}, "v2": {"a": "2", "b": "1"}, "v3": {"a": "2", "b": "1", "c": "1"}}
        self.historia = [("v3", "Actualiza vault Markdown"), ("v2", f"{PUBLICA} IusGraph"), ("v1", "Actualiza Dataset Card")]
        self.commits = []

    def list_repo_refs(self, repo, repo_type):
        return N(branches=[N(name="main", target_commit=self.historia[0][0])])

    def list_repo_tree(self, repo, recursive, revision, repo_type):
        return [N(path="carpeta"), *(N(path=p, blob_id=b) for p, b in self.versiones[revision].items())]

    def list_repo_commits(self, repo, repo_type, revision=None):
        return [N(commit_id=c, title=t) for c, t in self.historia]

    def create_commit(self, repo, operaciones, commit_message, repo_type, parent_commit):
        assert parent_commit == self.historia[0][0]
        self.commits.append([(type(o).__name__, o.path_in_repo) for o in operaciones])
        self.versiones["v4"] = self.versiones["v1"]
        self.historia.insert(0, ("v4", commit_message))


def test_vuelve_a_antes_de_la_ultima_publicacion_y_se_puede_deshacer():
    pytest.importorskip("huggingface_hub")
    h = Hub()
    assert volver(h, "r", "anterior") == ("v1", ["a"], ["c"]) and not h.commits  # sin aplicar no cambia nada
    assert volver(h, "r", "anterior", aplicar=True) == ("v1", ["a"], ["c"])
    assert h.commits == [[("CommitOperationCopy", "a"), ("CommitOperationDelete", "c")]]
    assert recien_vuelto(h, "r")
    assert volver(h, "r", "anterior") == ("v3", ["a", "c"], [])  # volver también se deshace
    assert Cambios({"relaciones nuevas": ["x"]}).destino() == "solo" and Cambios({"relaciones nuevas": ["x"]}, recien_vuelto=True).destino() == "persona"


def test_sin_publicaciones_no_hay_a_donde_volver():
    h = Hub()
    h.historia = [("v1", "Actualiza Dataset Card")]
    with pytest.raises(SystemExit):
        volver(h, "r", "anterior")
