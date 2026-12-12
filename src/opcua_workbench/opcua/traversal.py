"""Bounded breadth-first address-space download.

The download is a budgeted request, not an inventory: ``max_nodes``, ``max_depth``
and the per-node reference cap bound it, every cut is recorded, and a node the
server refused is listed as inaccessible instead of omitted silently.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from ..defaults import DEFAULT_READ_ATTRIBUTE_CHUNK_NODES
from ..models import (
    AddressSpace,
    BrowseOptions,
    ChildEntry,
    DownloadProgress,
    Edge,
    NamespaceEntry,
    NodeRecord,
    TraversalConfig,
    utc_now,
)
from . import node_reader

ProgressCallback = Callable[[DownloadProgress], None]
StopCheck = Callable[[], bool]


def _batches(items: list[str], size: int) -> list[list[str]]:
    step = max(1, int(size))
    return [items[start : start + step] for start in range(0, len(items), step)]


async def _browse_one(
    session: object, node_id: str, options: BrowseOptions, semaphore: asyncio.Semaphore
) -> tuple[list[ChildEntry] | None, str]:
    async with semaphore:
        try:
            return await node_reader.browse_children(session, node_id, options), ""
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}"


async def download(
    session: object,
    config: TraversalConfig,
    *,
    namespaces: list[NamespaceEntry] | None = None,
    endpoint_url: str = "",
    progress: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
) -> AddressSpace:
    """Walk the hierarchy from the configured roots within the configured budget."""
    cfg = config.normalised()
    space = AddressSpace(
        endpoint_url=endpoint_url,
        roots=list(cfg.start_node_ids),
        namespaces=list(namespaces or []),
        config=cfg,
    )
    options = BrowseOptions(max_references_per_node=cfg.max_references_per_node)
    semaphore = asyncio.Semaphore(cfg.concurrency)
    depth_of: dict[str, int] = {}
    for root in cfg.start_node_ids:
        space.nodes[root] = NodeRecord(node_id=root, depth=0)
        depth_of[root] = 0
    frontier = list(cfg.start_node_ids)

    while frontier:
        if should_stop is not None and should_stop():
            space.cancelled = True
            break
        next_frontier: list[str] = []
        for batch in _batches(frontier, cfg.batch_size):
            results = await asyncio.gather(
                *(_browse_one(session, node_id, options, semaphore) for node_id in batch)
            )
            for node_id, (children, error) in zip(batch, results, strict=True):
                if error:
                    space.inaccessible[node_id] = error
                    continue
                for child in children or []:
                    depth = depth_of.get(node_id, 0) + 1
                    if cfg.max_depth and depth > cfg.max_depth:
                        space.references_not_included += 1
                        continue
                    if child.node_id not in space.nodes:
                        if len(space.nodes) >= cfg.max_nodes:
                            space.limits_hit = True
                            space.references_not_included += 1
                            continue
                        space.nodes[child.node_id] = NodeRecord(node_id=child.node_id, depth=depth)
                        depth_of[child.node_id] = depth
                        next_frontier.append(child.node_id)
                    space.edges.append(
                        Edge(
                            source=node_id,
                            target=child.node_id,
                            reference_type=child.reference_type,
                        )
                    )
            if progress is not None:
                progress(
                    DownloadProgress(
                        phase="browsing",
                        nodes=len(space.nodes),
                        edges=len(space.edges),
                        browsed=len(depth_of) - len(next_frontier),
                        message=f"Browsing: {len(space.nodes)} node(s), {len(space.edges)} reference(s)",
                    )
                )
        frontier = next_frontier

    await _read_nodes(session, space, progress=progress, should_stop=should_stop)
    space.finished = utc_now()
    if progress is not None:
        progress(
            DownloadProgress(
                phase="done",
                nodes=space.node_count,
                edges=space.edge_count,
                message=space.summary_text(),
            )
        )
    return space


async def _read_nodes(
    session: object,
    space: AddressSpace,
    *,
    progress: ProgressCallback | None,
    should_stop: StopCheck | None,
) -> None:
    node_ids = list(space.nodes)
    if not node_ids:
        return
    config = space.config
    for batch in _batches(node_ids, min(DEFAULT_READ_ATTRIBUTE_CHUNK_NODES, config.max_nodes)):
        if should_stop is not None and should_stop():
            space.cancelled = True
            return
        try:
            snapshots = await node_reader.read_snapshots(
                session,
                batch,
                include_values=config.include_values,
                include_description=config.include_description,
                chunk_size=len(batch),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            for node_id in batch:
                space.inaccessible[node_id] = f"{type(exc).__name__}: {exc}"
            continue
        for node_id, details in snapshots.items():
            record = space.nodes.get(node_id)
            if record is None:
                continue
            record.browse_name = details.browse_name
            record.display_name = details.display_name
            record.node_class = details.node_class
            record.data_type = details.data_type
            record.value_rank = details.value_rank
            record.value_text = details.value_text
            record.description = details.description
            record.namespace_uri = space.namespace_uri_of(node_id)
            record.attributes = list(details.attributes)
            for attribute in details.attributes:
                if not attribute.available:
                    record.unavailable[attribute.name] = attribute.status
            record.errors.extend(details.notes)
        missing = [node_id for node_id in batch if node_id not in snapshots]
        for node_id in missing:
            space.inaccessible[node_id] = "the server returned no attribute reply"
        if progress is not None:
            progress(
                DownloadProgress(
                    phase="reading",
                    nodes=len(space.nodes),
                    edges=len(space.edges),
                    message=f"Reading attributes: {min(len(space.inaccessible), len(node_ids))} of {len(node_ids)} node(s) checked",
                )
            )
