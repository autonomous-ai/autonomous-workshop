"""Immutable outputs owned by the Make stage."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from workshop._validation import bounded_text, copy_json_mapping
from workshop.artifacts.core import (
    MAX_CAD_FILE_BYTES,
    MAX_CAD_TOTAL_BYTES,
    ArtifactManifest,
    build_artifact_manifest,
)
from workshop.errors import ArtifactError, ContractError


def made_manifest(root: Path, created_at: str) -> ArtifactManifest:
    """The manifest of a Make product tree, under the sealed CAD tree
    limits: a one-Component kit's whole-kit STEP is far above a Pack
    member (Kyoto kit, 2026-11-30)."""

    return build_artifact_manifest(
        root,
        created_at=created_at,
        maximum_file_bytes=MAX_CAD_FILE_BYTES,
        maximum_total_bytes=MAX_CAD_TOTAL_BYTES,
    )


def _fresh_manifest(root: Path, manifest: ArtifactManifest) -> ArtifactManifest:
    current = made_manifest(root, created_at=manifest.created_at)
    if current.to_dict() != manifest.to_dict():
        raise ArtifactError("artifact bytes changed after the job completed")
    return current


@dataclass(frozen=True)
class Made:
    """One immutable toy or game revision returned by Make."""

    artifact_root: Path
    artifact_manifest: ArtifactManifest
    product: Mapping[str, Any]

    def __post_init__(self) -> None:
        root = Path(self.artifact_root)
        if not root.is_absolute() or root.is_symlink() or not root.is_dir():
            raise ContractError("Made artifact_root must be an absolute regular directory")
        if not isinstance(self.artifact_manifest, ArtifactManifest):
            raise ContractError("Made requires an ArtifactManifest")
        product = copy_json_mapping(self.product, "Made product", nonempty=True)
        for key in ("title", "summary"):
            bounded_text(product.get(key), "Made product %s" % key, 2_000)
        _fresh_manifest(root, self.artifact_manifest)
        object.__setattr__(self, "artifact_root", root.resolve(strict=True))
        object.__setattr__(self, "product", product)

    @classmethod
    def from_root(cls, artifact_root: Path, product: Mapping[str, Any]) -> "Made":
        root = Path(artifact_root).resolve(strict=True)
        return cls(
            root,
            made_manifest(root, created_at="content-addressed"),
            product,
        )

    @property
    def artifact_sha256(self) -> str:
        return self.artifact_manifest.artifact_sha256

    def assert_current(self) -> None:
        _fresh_manifest(self.artifact_root, self.artifact_manifest)


__all__ = ["Made", "made_manifest"]
