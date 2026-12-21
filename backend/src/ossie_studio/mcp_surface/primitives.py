"""Registre des primitives : pour chaque identifiant du catalogue, ses arguments
et son code. Un test vérifie que catalogue et registre concordent."""

from __future__ import annotations

from collections.abc import Mapping

from ossie_studio.mcp_surface import (
    admin_tools,
    contrat_files,
    contrat_messages,
    contrat_writes,
    document_reads,
    document_writes,
    page_links,
    reads,
    references,
    remark_tools,
    schemas,
    source_writes,
    write_guide,
    writes,
)
from ossie_studio.mcp_surface import preparation as prep
from ossie_studio.mcp_surface.branch import BranchArgs, SourceArgs, ViewParam
from ossie_studio.mcp_surface.core import (
    Implementation,
    PrimitiveContext,
    PrimitiveError,
)

__all__ = ["IMPLEMENTATIONS", "PrimitiveContext", "PrimitiveError"]

IMPLEMENTATIONS: Mapping[str, Implementation] = {
    "list_spaces": Implementation(ViewParam, reads.list_spaces),
    "list_versions": Implementation(BranchArgs, reads.list_versions),
    # Pages de l'application (08/12/2026)
    "get_current_page": Implementation(ViewParam, page_links.get_current_page),
    "get_document_url": Implementation(page_links.DocumentUrlArgs, page_links.get_document_url),
    "snapshot_model": Implementation(admin_tools.SnapshotModelArgs, admin_tools.snapshot_model),
    "query_logs": Implementation(admin_tools.QueryLogsArgs, admin_tools.query_logs),
    "list_companion_turns": Implementation(
        admin_tools.ListTurnsArgs, admin_tools.list_companion_turns
    ),
    "read_companion_turn": Implementation(
        admin_tools.ReadTurnArgs, admin_tools.read_companion_turn
    ),
    "get_my_draft": Implementation(BranchArgs, reads.get_my_draft),
    "get_publish_readiness": Implementation(BranchArgs, reads.get_publish_readiness),
    # Préparer la publication (brouillon de la personne)
    "get_merge_conflicts": Implementation(prep.MergeConflictsArgs, prep.get_merge_conflicts),
    "resolve_merge": Implementation(prep.ResolveMergeArgs, prep.resolve_merge),
    "auto_merge": Implementation(BranchArgs, prep.auto_merge),
    "list_impacts": Implementation(BranchArgs, prep.list_impacts),
    "verify_impact": Implementation(prep.ImpactArgs, prep.verify_impact),
    "get_validation_log": Implementation(prep.ValidationLogArgs, prep.get_validation_log),
    "get_commit_message": Implementation(BranchArgs, prep.get_commit_message),
    "set_commit_message": Implementation(prep.CommitMessageArgs, prep.set_commit_message),
    # Lire un schéma, quel que soit son domaine (ticket 06ef8679)
    "read_schema": Implementation(schemas.ReadSchemaArgs, schemas.read_schema),
    "get_reference_graph": Implementation(
        references.ReferenceGraphArgs, references.get_reference_graph
    ),
    # Cartographie applicative (ticket 72ce32b3)
    "get_review": Implementation(SourceArgs, reads.get_review),
    # Écriture et lecture communes par type de document (epic « Primitives MCP — écriture commune »)
    "write_documents": Implementation(
        document_writes.WriteDocumentsArgs, document_writes.write_documents
    ),
    "patch_document": Implementation(
        document_writes.PatchDocumentArgs, document_writes.patch_document
    ),
    "list_documents": Implementation(
        document_reads.ListDocumentsArgs, document_reads.list_documents
    ),
    "read_document": Implementation(document_reads.ReadDocumentArgs, document_reads.read_document),
    "list_document_types": Implementation(
        write_guide.ListDocumentTypesArgs, write_guide.list_document_types
    ),
    "describe_standard": Implementation(
        write_guide.DescribeStandardArgs, write_guide.describe_standard
    ),
    # Écriture (brouillon de la personne)
    "retain_asset": Implementation(writes.RetainArgs, writes.retain_asset),
    "remove_asset": Implementation(writes.ObjectWriteArgs, writes.remove_asset),
    "enrich_asset": Implementation(writes.EnrichArgs, writes.enrich_asset),
    "refresh_assets": Implementation(writes.RefreshArgs, writes.refresh_assets),
    "apply_review": Implementation(writes.ApplyReviewArgs, writes.apply_review),
    # Remarques : lire et répondre pour le compte de la personne (epic « Remarques », ticket 6)
    "list_remarks": Implementation(remark_tools.ListRemarksArgs, remark_tools.list_remarks),
    "read_remark": Implementation(remark_tools.RemarkArgs, remark_tools.read_remark),
    "reply_remark": Implementation(remark_tools.ReplyRemarkArgs, remark_tools.reply_remark),
    # Sources (option 1 : réutilise l'écran des sources tel quel, ticket 1920df67)
    "declare_source": Implementation(
        source_writes.DeclareSourceArgs, source_writes.declare_source_primitive
    ),
    "update_source": Implementation(
        source_writes.UpdateSourceArgs, source_writes.update_source_primitive
    ),
    "delete_source": Implementation(writes.SourceWriteArgs, source_writes.delete_source_primitive),
    "collect_source": Implementation(source_writes.CollectSourceArgs, source_writes.collect_source),
    "get_collect_status": Implementation(writes.SourceWriteArgs, source_writes.get_collect_status),
    "list_contract_naming_presets": Implementation(
        BranchArgs, source_writes.list_contract_naming_presets
    ),
    "deposit_contract": Implementation(
        contrat_writes.DepositContractArgs, contrat_writes.deposit_contract
    ),
    "remove_contract": Implementation(
        contrat_writes.ContractVersionArgs, contrat_writes.remove_contract
    ),
    # Exposer un contrat collecté, nommé par la règle de la source (ticket 1ffc4aab).
    "expose_contract": Implementation(
        contrat_writes.ExposeContractArgs, contrat_writes.expose_contract
    ),
    # Associer des contrats : le même calcul que l'écran (ticket 551113b9).
    "associate_contracts": Implementation(
        contrat_writes.AssociateContractsArgs, contrat_writes.associate_contracts
    ),
    # Version par URL, d'un contrat ou d'un schéma complémentaire (ticket 61508122).
    "deposit_contract_from_url": Implementation(
        contrat_writes.DepositFromUrlArgs, contrat_writes.deposit_contract_from_url
    ),
    # Contrat de fichiers, écrit élément par élément (ticket 5a6c232e).
    "create_files_contract_version": Implementation(
        contrat_files.CreateFilesVersionArgs, contrat_files.create_files_contract_version
    ),
    "set_files_contract_version_note": Implementation(
        contrat_files.FilesVersionNoteArgs, contrat_files.set_files_contract_version_note
    ),
    "write_files_contract": Implementation(
        contrat_files.WriteFilesContractArgs, contrat_files.write_files_contract
    ),
    "remove_files_contract_items": Implementation(
        contrat_files.RemoveFilesItemsArgs, contrat_files.remove_files_contract_items
    ),
    # Contrat de messages (MOM), écrit canal par canal (ticket 49e90b62).
    "create_messages_contract_version": Implementation(
        contrat_messages.CreateMessagesVersionArgs,
        contrat_messages.create_messages_contract_version,
    ),
    "write_messages_contract": Implementation(
        contrat_messages.WriteMessagesContractArgs, contrat_messages.write_messages_contract
    ),
    "remove_messages_contract_channels": Implementation(
        contrat_messages.RemoveMessagesChannelsArgs,
        contrat_messages.remove_messages_contract_channels,
    ),
}
