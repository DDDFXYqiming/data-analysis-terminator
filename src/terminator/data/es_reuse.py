"""Conservative, read-only evidence for a mixed ES report's sealed statistics.

Unknown server topology/security responses never justify a cache hit.
"""
from __future__ import annotations

from terminator.data.revisions import digest


def observable_revision(es, index, *, index_local=False) -> str | None:
    """Attest the visible concrete index and current, readable service identity.

    Only evidence about an already-published paragraph opts out of unrelated
    cluster-state changes. Existing report/cache gates keep the stricter stamp.
    """
    if not index or any(c in index for c in "*,?/:\\ ") or index == "_all":
        return None
    try:
        client = es.options(request_timeout=3, max_retries=0)
        privileges = client.security.get_user_privileges()
        groups = privileges["indices"]
        # Dynamic document/field security can change the effective view without
        # an index write. Only attest an unrestricted current service identity.
        if (not isinstance(groups, list) or not groups
                or any(not isinstance(group, dict) or group.get("query") or group.get("field_security")
                       for group in groups)):
            return None
        principal = client.security.authenticate()
        if not isinstance(principal.get("username"), str):
            return None
        # A metadata-only privilege is not a permit to reuse data.
        access = client.count(index=index, query={"match_none": {}})
        if access.get("terminated_early") or not _all_shards(access["_shards"]):
            return None
        state = client.cluster.state(
            metric="version,metadata,nodes", index=index,
            filter_path="cluster_uuid,state_uuid,metadata.indices.*.mapping_version,"
                        "metadata.indices.*.settings_version,metadata.indices.*.primary_terms,nodes.*.ephemeral_id",
        )
        metadata = state["metadata"]["indices"]
        if set(metadata) != {index} or not state.get("cluster_uuid") or not state.get("state_uuid"):
            return None
        versions = metadata[index]
        if (type(versions.get("mapping_version")) is not int or type(versions.get("settings_version")) is not int
                or not isinstance(versions.get("primary_terms"), dict) or not versions["primary_terms"]):
            return None
        response = client.indices.stats(
            index=index, metric="docs,refresh", level="shards",
            filter_path="_shards,indices.*.uuid,indices.*.shards.*.seq_no,indices.*.shards.*.routing,"
                        "indices.*.shards.*.docs,indices.*.shards.*.refresh",
        )
        if not _all_shards(response["_shards"]) or set(response["indices"]) != {index}:
            return None
        item = response["indices"][index]
        shards = item["shards"]
        if not isinstance(item["uuid"], str) or not shards or shards.keys() != versions["primary_terms"].keys():
            return None
        stamps = {}
        for key, copies in shards.items():
            # Cannot prove equal visible generations across independently
            # refreshed replicas. Fall back rather than pick a different view.
            if len(copies) != 1:
                return None
            entry = copies[0]
            routing = entry["routing"]
            node = state["nodes"][routing["node"]]["ephemeral_id"]
            if routing["state"] != "STARTED" or routing["primary"] is not True or not node:
                return None
            seq, refresh, docs = entry["seq_no"], entry["refresh"], entry["docs"]
            values = (seq["max_seq_no"], seq["global_checkpoint"], refresh["total"], refresh["external_total"],
                      docs["count"], docs["deleted"])
            if any(type(v) is not int for v in values) or values[0] != values[1]:
                return None
            stamps[key] = [routing["node"], node, *values]
        # Only the digest is ever retained; no server identity, grant, or
        # authentication descriptor is persisted or returned to the caller.
        state_component = "index-local-term-evidence-v1" if index_local else state["state_uuid"]
        return digest([state["cluster_uuid"], state_component, index, item["uuid"], versions, stamps,
                       dict(principal), dict(privileges)])
    except Exception:
        # Security disabled, permission metadata denied, old ES, unknown
        # refresh topology, and outages all take the normal fresh PIT path.
        return None


def _all_shards(shards) -> bool:
    total = shards.get("total")
    return type(total) is int and total > 0 and shards.get("successful") == total and shards.get("failed") == 0
