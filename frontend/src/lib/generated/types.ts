
/**
 * GENERATED FILE. Do not edit manually.
 * Source: backend/scripts/export_openapi.py (all optional routers enabled).
 */

export type ApiPaths = {
  "/api/v1/admin/audit-logs": {
    get: {"operationId":"list_audit_logs_api_v1_admin_audit_logs_get","tags":["admin"]};
  };
  "/api/v1/admin/metrics": {
    get: {"operationId":"get_metrics_api_v1_admin_metrics_get","tags":["admin"]};
  };
  "/api/v1/admin/users": {
    get: {"operationId":"list_users_api_v1_admin_users_get","tags":["admin"]};
  };
  "/api/v1/admin/users/{user_id}": {
    get: {"operationId":"get_user_api_v1_admin_users__user_id__get","tags":["admin"]};
  };
  "/api/v1/admin/users/{user_id}/status": {
    patch: {"operationId":"update_user_status_api_v1_admin_users__user_id__status_patch","tags":["admin"]};
  };
  "/api/v1/agent/definitions": {
    get: {"operationId":"list_agent_definitions_api_v1_agent_definitions_get","tags":["agent"]};
    post: {"operationId":"create_agent_definition_api_v1_agent_definitions_post","tags":["agent"]};
  };
  "/api/v1/agent/runs": {
    get: {"operationId":"list_agent_runs_api_v1_agent_runs_get","tags":["agent"]};
    post: {"operationId":"create_agent_run_api_v1_agent_runs_post","tags":["agent"]};
  };
  "/api/v1/agent/runs/{run_id}": {
    get: {"operationId":"get_agent_run_api_v1_agent_runs__run_id__get","tags":["agent"]};
  };
  "/api/v1/agent/workflow-runs": {
    post: {"operationId":"start_agent_workflow_api_v1_agent_workflow_runs_post","tags":["agent"]};
  };
  "/api/v1/agent/workflow-runs/{workflow_id}": {
    get: {"operationId":"get_agent_workflow_api_v1_agent_workflow_runs__workflow_id__get","tags":["agent"]};
  };
  "/api/v1/agent/workflow-runs/{workflow_id}/approvals/{approval_id}": {
    post: {"operationId":"approve_agent_workflow_api_v1_agent_workflow_runs__workflow_id__approvals__approval_id__post","tags":["agent"]};
  };
  "/api/v1/agent/workflow-runs/{workflow_id}/cancel": {
    post: {"operationId":"cancel_agent_workflow_api_v1_agent_workflow_runs__workflow_id__cancel_post","tags":["agent"]};
  };
  "/api/v1/agent/workflow-runs/{workflow_id}/resume": {
    post: {"operationId":"resume_agent_workflow_api_v1_agent_workflow_runs__workflow_id__resume_post","tags":["agent"]};
  };
  "/api/v1/ai/assistant/capabilities": {
    get: {"operationId":"assistant_capabilities_api_v1_ai_assistant_capabilities_get","tags":["ai"]};
  };
  "/api/v1/ai/audio/transcriptions": {
    post: {"operationId":"transcribe_audio_api_v1_ai_audio_transcriptions_post","tags":["ai","speech"]};
  };
  "/api/v1/ai/conversations/{conversation_id}/messages": {
    get: {"operationId":"list_conversation_messages_api_v1_ai_conversations__conversation_id__messages_get","tags":["ai"]};
  };
  "/api/v1/ai/conversations/{conversation_id}/pending-approval": {
    get: {"operationId":"get_pending_conversation_approval_api_v1_ai_conversations__conversation_id__pending_approval_get","tags":["ai"]};
  };
  "/api/v1/ai/documents": {
    get: {"operationId":"list_documents_api_v1_ai_documents_get","tags":["ai"]};
    post: {"operationId":"create_document_api_v1_ai_documents_post","tags":["ai"]};
  };
  "/api/v1/ai/documents/{document_id}": {
    get: {"operationId":"get_document_api_v1_ai_documents__document_id__get","tags":["ai"]};
  };
  "/api/v1/ai/documents/upload": {
    post: {"operationId":"upload_document_api_v1_ai_documents_upload_post","tags":["ai"]};
  };
  "/api/v1/ai/evaluation-datasets": {
    get: {"operationId":"list_datasets_api_v1_ai_evaluation_datasets_get","tags":["ai"]};
    post: {"operationId":"create_dataset_api_v1_ai_evaluation_datasets_post","tags":["ai"]};
  };
  "/api/v1/ai/evaluation-datasets/{dataset_id}": {
    patch: {"operationId":"update_dataset_api_v1_ai_evaluation_datasets__dataset_id__patch","tags":["ai"]};
  };
  "/api/v1/ai/evaluation-datasets/{dataset_id}/cases": {
    get: {"operationId":"list_dataset_cases_api_v1_ai_evaluation_datasets__dataset_id__cases_get","tags":["ai"]};
    post: {"operationId":"create_dataset_case_api_v1_ai_evaluation_datasets__dataset_id__cases_post","tags":["ai"]};
  };
  "/api/v1/ai/evaluation-datasets/{dataset_id}/run": {
    post: {"operationId":"run_evaluation_api_v1_ai_evaluation_datasets__dataset_id__run_post","tags":["ai"]};
  };
  "/api/v1/ai/evaluation-runs": {
    get: {"operationId":"list_evaluation_runs_api_v1_ai_evaluation_runs_get","tags":["ai"]};
  };
  "/api/v1/ai/overview": {
    get: {"operationId":"get_overview_api_v1_ai_overview_get","tags":["ai"]};
  };
  "/api/v1/ai/prompts": {
    get: {"operationId":"list_prompt_templates_api_v1_ai_prompts_get","tags":["ai"]};
    post: {"operationId":"create_prompt_template_api_v1_ai_prompts_post","tags":["ai"]};
  };
  "/api/v1/ai/prompts/{template_id}": {
    patch: {"operationId":"update_prompt_template_api_v1_ai_prompts__template_id__patch","tags":["ai"]};
  };
  "/api/v1/ai/prompts/{template_id}/versions": {
    get: {"operationId":"list_prompt_versions_api_v1_ai_prompts__template_id__versions_get","tags":["ai"]};
    post: {"operationId":"create_prompt_version_api_v1_ai_prompts__template_id__versions_post","tags":["ai"]};
  };
  "/api/v1/ai/prompts/{template_id}/versions/{version_id}": {
    patch: {"operationId":"update_prompt_version_api_v1_ai_prompts__template_id__versions__version_id__patch","tags":["ai"]};
  };
  "/api/v1/ai/providers": {
    get: {"operationId":"list_providers_api_v1_ai_providers_get","tags":["ai"]};
  };
  "/api/v1/ai/providers/{provider_key}/test": {
    post: {"operationId":"test_provider_connection_api_v1_ai_providers__provider_key__test_post","tags":["ai"]};
  };
  "/api/v1/ai/retrieve": {
    post: {"operationId":"retrieve_chunks_api_v1_ai_retrieve_post","tags":["ai"]};
  };
  "/api/v1/ai/reviews": {
    get: {"operationId":"list_reviews_api_v1_ai_reviews_get","tags":["ai"]};
  };
  "/api/v1/ai/reviews/{review_id}/decision": {
    post: {"operationId":"decide_review_api_v1_ai_reviews__review_id__decision_post","tags":["ai"]};
  };
  "/api/v1/ai/runs": {
    get: {"operationId":"list_runs_api_v1_ai_runs_get","tags":["ai"]};
    post: {"operationId":"create_run_api_v1_ai_runs_post","tags":["ai"]};
  };
  "/api/v1/ai/runs/{run_id}/approvals/{approval_id}": {
    get: {"operationId":"preview_assistant_approval_api_v1_ai_runs__run_id__approvals__approval_id__get","tags":["ai"]};
    post: {"operationId":"decide_assistant_approval_api_v1_ai_runs__run_id__approvals__approval_id__post","tags":["ai"]};
  };
  "/api/v1/ai/runs/{run_id}/feedback": {
    get: {"operationId":"list_feedback_api_v1_ai_runs__run_id__feedback_get","tags":["ai"]};
    post: {"operationId":"create_feedback_api_v1_ai_runs__run_id__feedback_post","tags":["ai"]};
  };
  "/api/v1/ai/runs/{run_id}/reviews": {
    post: {"operationId":"create_review_api_v1_ai_runs__run_id__reviews_post","tags":["ai"]};
  };
  "/api/v1/ai/stream": {
    post: {"operationId":"stream_ai_run_api_v1_ai_stream_post","tags":["ai"]};
  };
  "/api/v1/ai/turns/status": {
    get: {"operationId":"assistant_turn_status_api_v1_ai_turns_status_get","tags":["ai"]};
  };
  "/api/v1/auth/forgot-password": {
    post: {"operationId":"forgot_password_api_v1_auth_forgot_password_post","tags":["auth"]};
  };
  "/api/v1/auth/logout": {
    post: {"operationId":"logout_api_v1_auth_logout_post","tags":["auth"]};
  };
  "/api/v1/auth/me": {
    get: {"operationId":"me_api_v1_auth_me_get","tags":["auth"]};
  };
  "/api/v1/auth/mfa/disable": {
    post: {"operationId":"mfa_disable_api_v1_auth_mfa_disable_post","tags":["auth"]};
  };
  "/api/v1/auth/mfa/enable": {
    post: {"operationId":"mfa_enable_api_v1_auth_mfa_enable_post","tags":["auth"]};
  };
  "/api/v1/auth/mfa/verify": {
    post: {"operationId":"mfa_verify_api_v1_auth_mfa_verify_post","tags":["auth"]};
  };
  "/api/v1/auth/refresh": {
    post: {"operationId":"refresh_api_v1_auth_refresh_post","tags":["auth"]};
  };
  "/api/v1/auth/resend-verification": {
    post: {"operationId":"resend_verification_api_v1_auth_resend_verification_post","tags":["auth"]};
  };
  "/api/v1/auth/reset-password": {
    post: {"operationId":"reset_password_api_v1_auth_reset_password_post","tags":["auth"]};
  };
  "/api/v1/auth/sign-in": {
    post: {"operationId":"sign_in_api_v1_auth_sign_in_post","tags":["auth"]};
  };
  "/api/v1/auth/sign-up": {
    post: {"operationId":"sign_up_api_v1_auth_sign_up_post","tags":["auth"]};
  };
  "/api/v1/auth/verify-email": {
    post: {"operationId":"verify_email_api_v1_auth_verify_email_post","tags":["auth"]};
  };
  "/api/v1/calendar/items": {
    get: {"operationId":"list_calendar_items_api_v1_calendar_items_get","tags":["calendar"]};
    post: {"operationId":"create_calendar_item_api_v1_calendar_items_post","tags":["calendar"]};
  };
  "/api/v1/mcp/admin/servers": {
    get: {"operationId":"get_configurations_api_v1_mcp_admin_servers_get","tags":["mcp"]};
  };
  "/api/v1/mcp/admin/servers/{name}": {
    delete: {"operationId":"delete_configuration_api_v1_mcp_admin_servers__name__delete","tags":["mcp"]};
    get: {"operationId":"get_configuration_api_v1_mcp_admin_servers__name__get","tags":["mcp"]};
    put: {"operationId":"put_configuration_api_v1_mcp_admin_servers__name__put","tags":["mcp"]};
  };
  "/api/v1/mcp/admin/servers/{name}/disable": {
    post: {"operationId":"disable_server_api_v1_mcp_admin_servers__name__disable_post","tags":["mcp"]};
  };
  "/api/v1/mcp/admin/servers/{name}/reset": {
    post: {"operationId":"reset_configuration_api_v1_mcp_admin_servers__name__reset_post","tags":["mcp"]};
  };
  "/api/v1/mcp/admin/servers/discover": {
    post: {"operationId":"discover_configuration_api_v1_mcp_admin_servers_discover_post","tags":["mcp"]};
  };
  "/api/v1/mcp/connections": {
    get: {"operationId":"list_connections_api_v1_mcp_connections_get","tags":["mcp"]};
    post: {"operationId":"connect_api_v1_mcp_connections_post","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}": {
    delete: {"operationId":"disconnect_api_v1_mcp_connections__cid__delete","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/activity": {
    get: {"operationId":"activity_api_v1_mcp_connections__cid__activity_get","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/activity/page": {
    get: {"operationId":"activity_page_api_v1_mcp_connections__cid__activity_page_get","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/credentials": {
    patch: {"operationId":"rotate_credentials_api_v1_mcp_connections__cid__credentials_patch","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/discover": {
    post: {"operationId":"discover_api_v1_mcp_connections__cid__discover_post","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/test": {
    post: {"operationId":"test_connection_api_v1_mcp_connections__cid__test_post","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/tools": {
    put: {"operationId":"consent_api_v1_mcp_connections__cid__tools_put","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/page": {
    get: {"operationId":"connection_page_api_v1_mcp_connections_page_get","tags":["mcp"]};
  };
  "/api/v1/mcp/servers": {
    get: {"operationId":"list_servers_api_v1_mcp_servers_get","tags":["mcp"]};
  };
  "/api/v1/meetings": {
    get: {"operationId":"list_meetings_api_v1_meetings_get","tags":["meetings"]};
    post: {"operationId":"create_meeting_api_v1_meetings_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}": {
    get: {"operationId":"get_meeting_api_v1_meetings__meeting_id__get","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/abort": {
    post: {"operationId":"abort_meeting_api_v1_meetings__meeting_id__abort_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/actions": {
    get: {"operationId":"list_actions_api_v1_meetings__meeting_id__actions_get","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/actions/{action_id}": {
    patch: {"operationId":"update_action_api_v1_meetings__meeting_id__actions__action_id__patch","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/actions/approve": {
    post: {"operationId":"approve_actions_api_v1_meetings__meeting_id__actions_approve_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/actions/decline": {
    post: {"operationId":"decline_actions_api_v1_meetings__meeting_id__actions_decline_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/actions/execute": {
    post: {"operationId":"execute_actions_api_v1_meetings__meeting_id__actions_execute_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/analysis": {
    get: {"operationId":"latest_analysis_status_api_v1_meetings__meeting_id__analysis_get","tags":["meetings"]};
    post: {"operationId":"queue_analysis_api_v1_meetings__meeting_id__analysis_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/analysis/{run_id}": {
    get: {"operationId":"analysis_status_api_v1_meetings__meeting_id__analysis__run_id__get","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/analysis/{run_id}/cancel": {
    post: {"operationId":"cancel_analysis_api_v1_meetings__meeting_id__analysis__run_id__cancel_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/analysis/retry": {
    post: {"operationId":"retry_analysis_api_v1_meetings__meeting_id__analysis_retry_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/analyze": {
    post: {"operationId":"analyze_meeting_api_v1_meetings__meeting_id__analyze_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/ask": {
    post: {"operationId":"ask_meeting_api_v1_meetings__meeting_id__ask_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/decisions": {
    get: {"operationId":"list_decisions_api_v1_meetings__meeting_id__decisions_get","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/participants": {
    post: {"operationId":"add_participant_api_v1_meetings__meeting_id__participants_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/start": {
    post: {"operationId":"start_meeting_api_v1_meetings__meeting_id__start_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/stop": {
    post: {"operationId":"stop_meeting_api_v1_meetings__meeting_id__stop_post","tags":["meetings"]};
  };
  "/api/v1/meetings/{meeting_id}/transcript": {
    get: {"operationId":"get_meeting_transcript_api_v1_meetings__meeting_id__transcript_get","tags":["meetings"]};
    patch: {"operationId":"revise_meeting_transcript_api_v1_meetings__meeting_id__transcript_patch","tags":["meetings"]};
  };
  "/api/v1/memory": {
    get: {"operationId":"list_memories_api_v1_memory_get","tags":["memory"]};
    post: {"operationId":"create_memory_api_v1_memory_post","tags":["memory"]};
  };
  "/api/v1/memory/{memory_id}": {
    delete: {"operationId":"delete_memory_api_v1_memory__memory_id__delete","tags":["memory"]};
    get: {"operationId":"get_memory_api_v1_memory__memory_id__get","tags":["memory"]};
  };
  "/api/v1/memory/{memory_id}/confirm": {
    post: {"operationId":"confirm_memory_api_v1_memory__memory_id__confirm_post","tags":["memory"]};
  };
  "/api/v1/memory/{memory_id}/correct": {
    post: {"operationId":"correct_memory_api_v1_memory__memory_id__correct_post","tags":["memory"]};
  };
  "/api/v1/memory/{memory_id}/history": {
    get: {"operationId":"get_memory_history_api_v1_memory__memory_id__history_get","tags":["memory"]};
  };
  "/api/v1/memory/{memory_id}/reject": {
    post: {"operationId":"reject_memory_api_v1_memory__memory_id__reject_post","tags":["memory"]};
  };
  "/api/v1/memory/{memory_id}/versions": {
    get: {"operationId":"get_memory_versions_api_v1_memory__memory_id__versions_get","tags":["memory"]};
  };
  "/api/v1/memory/audit": {
    get: {"operationId":"list_audit_logs_api_v1_memory_audit_get","tags":["memory"]};
  };
  "/api/v1/memory/delete-all": {
    post: {"operationId":"delete_all_memories_api_v1_memory_delete_all_post","tags":["memory"]};
  };
  "/api/v1/memory/export": {
    get: {"operationId":"export_memories_api_v1_memory_export_get","tags":["memory"]};
  };
  "/api/v1/memory/forget/{memory_id}": {
    post: {"operationId":"forget_memory_api_v1_memory_forget__memory_id__post","tags":["memory"]};
  };
  "/api/v1/memory/search": {
    post: {"operationId":"search_memories_api_v1_memory_search_post","tags":["memory"]};
  };
  "/api/v1/messaging/channels": {
    get: {"operationId":"channels_api_v1_messaging_channels_get","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/channels/{provider}": {
    delete: {"operationId":"disconnect_api_v1_messaging_channels__provider__delete","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/diagnostics": {
    get: {"operationId":"diagnostics_api_v1_messaging_diagnostics_get","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/health": {
    get: {"operationId":"messaging_health_api_v1_messaging_health_get","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/installations": {
    get: {"operationId":"installations_api_v1_messaging_installations_get","tags":["messaging","messaging"]};
    post: {"operationId":"create_installation_route_api_v1_messaging_installations_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/installations/{installation_id}": {
    delete: {"operationId":"revoke_installation_route_api_v1_messaging_installations__installation_id__delete","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/installations/{installation_id}/revocation/finalize": {
    post: {"operationId":"finalize_revocation_route_api_v1_messaging_installations__installation_id__revocation_finalize_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/installations/{installation_id}/rotate": {
    post: {"operationId":"rotate_installation_route_api_v1_messaging_installations__installation_id__rotate_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/installations/{installation_id}/test": {
    post: {"operationId":"test_installation_route_api_v1_messaging_installations__installation_id__test_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/installations/{installation_id}/webhook": {
    get: {"operationId":"inspect_webhook_api_v1_messaging_installations__installation_id__webhook_get","tags":["messaging","messaging"]};
    post: {"operationId":"configure_webhook_api_v1_messaging_installations__installation_id__webhook_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/installations/{installation_id}/webhook/reconcile": {
    post: {"operationId":"reconcile_webhook_api_v1_messaging_installations__installation_id__webhook_reconcile_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/messages": {
    get: {"operationId":"messages_api_v1_messaging_messages_get","tags":["messaging","messaging"]};
    post: {"operationId":"send_api_v1_messaging_messages_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/messages/{job_id}/cancel": {
    post: {"operationId":"cancel_message_api_v1_messaging_messages__job_id__cancel_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/messages/{job_id}/resend": {
    post: {"operationId":"resend_message_api_v1_messaging_messages__job_id__resend_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/pair": {
    post: {"operationId":"pair_api_v1_messaging_pair_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/pair/{pair_id}": {
    delete: {"operationId":"pair_cancel_api_v1_messaging_pair__pair_id__delete","tags":["messaging","messaging"]};
    get: {"operationId":"pair_view_api_v1_messaging_pair__pair_id__get","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/pair/{pair_id}/confirm": {
    post: {"operationId":"pair_confirm_api_v1_messaging_pair__pair_id__confirm_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/pair/current/{provider}": {
    get: {"operationId":"current_pair_view_api_v1_messaging_pair_current__provider__get","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/readiness": {
    get: {"operationId":"ai_readiness_api_v1_messaging_readiness_get","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/readiness/test": {
    post: {"operationId":"test_ai_readiness_api_v1_messaging_readiness_test_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/webhooks/telegram": {
    post: {"operationId":"telegram_api_v1_messaging_webhooks_telegram_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/webhooks/telegram/{installation_id}": {
    post: {"operationId":"telegram_installation_api_v1_messaging_webhooks_telegram__installation_id__post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/webhooks/whatsapp": {
    get: {"operationId":"whatsapp_challenge_api_v1_messaging_webhooks_whatsapp_get","tags":["messaging","messaging"]};
    post: {"operationId":"whatsapp_api_v1_messaging_webhooks_whatsapp_post","tags":["messaging","messaging"]};
  };
  "/api/v1/messaging/webhooks/whatsapp/{installation_id}": {
    get: {"operationId":"whatsapp_challenge_installation_api_v1_messaging_webhooks_whatsapp__installation_id__get","tags":["messaging","messaging"]};
    post: {"operationId":"whatsapp_installation_api_v1_messaging_webhooks_whatsapp__installation_id__post","tags":["messaging","messaging"]};
  };
  "/api/v1/notes": {
    get: {"operationId":"list_notes_api_v1_notes_get","tags":["notes"]};
    post: {"operationId":"create_note_api_v1_notes_post","tags":["notes"]};
  };
  "/api/v1/notes/{note_id}": {
    delete: {"operationId":"delete_note_api_v1_notes__note_id__delete","tags":["notes"]};
    get: {"operationId":"get_note_api_v1_notes__note_id__get","tags":["notes"]};
    patch: {"operationId":"update_note_api_v1_notes__note_id__patch","tags":["notes"]};
  };
  "/api/v1/notes/{note_id}/classify": {
    post: {"operationId":"classify_note_api_v1_notes__note_id__classify_post","tags":["notes"]};
  };
  "/api/v1/notes/{note_id}/enrich": {
    post: {"operationId":"enrich_note_api_v1_notes__note_id__enrich_post","tags":["notes"]};
  };
  "/api/v1/notes/{note_id}/propose-actions": {
    post: {"operationId":"propose_note_actions_api_v1_notes__note_id__propose_actions_post","tags":["notes"]};
  };
  "/api/v1/notes/{note_id}/related": {
    get: {"operationId":"related_notes_api_v1_notes__note_id__related_get","tags":["notes"]};
  };
  "/api/v1/notes/{note_id}/transform": {
    post: {"operationId":"transform_note_api_v1_notes__note_id__transform_post","tags":["notes"]};
  };
  "/api/v1/notes/from-transcript/{transcript_id}": {
    post: {"operationId":"create_note_from_transcript_api_v1_notes_from_transcript__transcript_id__post","tags":["notes"]};
  };
  "/api/v1/notes/search": {
    get: {"operationId":"search_notes_api_v1_notes_search_get","tags":["notes"]};
  };
  "/api/v1/notifications": {
    get: {"operationId":"list_notifications_api_v1_notifications_get","tags":["notifications"]};
  };
  "/api/v1/notifications/{notification_id}/read": {
    patch: {"operationId":"mark_read_api_v1_notifications__notification_id__read_patch","tags":["notifications"]};
  };
  "/api/v1/notifications/preferences": {
    get: {"operationId":"get_preferences_api_v1_notifications_preferences_get","tags":["notifications"]};
    put: {"operationId":"update_preferences_api_v1_notifications_preferences_put","tags":["notifications"]};
  };
  "/api/v1/notifications/read-all": {
    patch: {"operationId":"mark_all_read_api_v1_notifications_read_all_patch","tags":["notifications"]};
  };
  "/api/v1/observability/links": {
    get: {"operationId":"get_links_api_v1_observability_links_get","tags":["observability"]};
  };
  "/api/v1/observability/status": {
    get: {"operationId":"get_status_api_v1_observability_status_get","tags":["observability"]};
  };
  "/api/v1/organizations": {
    get: {"operationId":"list_organizations_api_v1_organizations_get","tags":["organizations"]};
    post: {"operationId":"create_organization_api_v1_organizations_post","tags":["organizations"]};
  };
  "/api/v1/organizations/{organization_id}": {
    get: {"operationId":"get_organization_api_v1_organizations__organization_id__get","tags":["organizations"]};
  };
  "/api/v1/organizations/{organization_id}/members": {
    get: {"operationId":"list_members_api_v1_organizations__organization_id__members_get","tags":["organizations"]};
    post: {"operationId":"add_member_api_v1_organizations__organization_id__members_post","tags":["organizations"]};
  };
  "/api/v1/organizations/{organization_id}/processing-policy": {
    patch: {"operationId":"update_processing_policy_api_v1_organizations__organization_id__processing_policy_patch","tags":["organizations"]};
  };
  "/api/v1/platform/admin/config": {
    get: {"operationId":"get_platform_config_api_v1_platform_admin_config_get","tags":["platform"]};
    put: {"operationId":"update_platform_config_api_v1_platform_admin_config_put","tags":["platform"]};
  };
  "/api/v1/platform/admin/email-templates": {
    get: {"operationId":"list_email_templates_api_v1_platform_admin_email_templates_get","tags":["platform"]};
    post: {"operationId":"create_email_template_api_v1_platform_admin_email_templates_post","tags":["platform"]};
  };
  "/api/v1/platform/admin/email-templates/{template_id}": {
    patch: {"operationId":"update_email_template_api_v1_platform_admin_email_templates__template_id__patch","tags":["platform"]};
  };
  "/api/v1/platform/admin/feature-flags": {
    get: {"operationId":"list_feature_flags_api_v1_platform_admin_feature_flags_get","tags":["platform"]};
    post: {"operationId":"create_feature_flag_api_v1_platform_admin_feature_flags_post","tags":["platform"]};
  };
  "/api/v1/platform/admin/feature-flags/{feature_flag_id}": {
    patch: {"operationId":"update_feature_flag_api_v1_platform_admin_feature_flags__feature_flag_id__patch","tags":["platform"]};
  };
  "/api/v1/platform/admin/plans": {
    get: {"operationId":"list_admin_plans_api_v1_platform_admin_plans_get","tags":["platform"]};
    post: {"operationId":"create_plan_api_v1_platform_admin_plans_post","tags":["platform"]};
  };
  "/api/v1/platform/admin/plans/{plan_id}": {
    patch: {"operationId":"update_plan_api_v1_platform_admin_plans__plan_id__patch","tags":["platform"]};
  };
  "/api/v1/platform/api-keys": {
    get: {"operationId":"list_api_keys_api_v1_platform_api_keys_get","tags":["platform"]};
    post: {"operationId":"create_api_key_api_v1_platform_api_keys_post","tags":["platform"]};
  };
  "/api/v1/platform/api-keys/{api_key_id}": {
    delete: {"operationId":"revoke_api_key_api_v1_platform_api_keys__api_key_id__delete","tags":["platform"]};
  };
  "/api/v1/platform/api-keys/{api_key_id}/rotate": {
    post: {"operationId":"rotate_api_key_api_v1_platform_api_keys__api_key_id__rotate_post","tags":["platform"]};
  };
  "/api/v1/platform/billing/plans": {
    get: {"operationId":"list_subscription_plans_api_v1_platform_billing_plans_get","tags":["platform"]};
  };
  "/api/v1/platform/billing/subscription": {
    get: {"operationId":"get_subscription_api_v1_platform_billing_subscription_get","tags":["platform"]};
    put: {"operationId":"select_subscription_plan_api_v1_platform_billing_subscription_put","tags":["platform"]};
  };
  "/api/v1/platform/entitlements/{entitlement_key}": {
    get: {"operationId":"get_entitlement_api_v1_platform_entitlements__entitlement_key__get","tags":["platform"]};
  };
  "/api/v1/platform/feature-flags": {
    get: {"operationId":"list_effective_feature_flags_api_v1_platform_feature_flags_get","tags":["platform"]};
  };
  "/api/v1/platform/metadata": {
    get: {"operationId":"get_platform_metadata_api_v1_platform_metadata_get","tags":["platform"]};
  };
  "/api/v1/platform/webhooks": {
    get: {"operationId":"list_webhooks_api_v1_platform_webhooks_get","tags":["platform"]};
    post: {"operationId":"create_webhook_api_v1_platform_webhooks_post","tags":["platform"]};
  };
  "/api/v1/platform/webhooks/{webhook_id}": {
    delete: {"operationId":"delete_webhook_api_v1_platform_webhooks__webhook_id__delete","tags":["platform"]};
    patch: {"operationId":"update_webhook_api_v1_platform_webhooks__webhook_id__patch","tags":["platform"]};
  };
  "/api/v1/platform/webhooks/{webhook_id}/test": {
    post: {"operationId":"test_webhook_api_v1_platform_webhooks__webhook_id__test_post","tags":["platform"]};
  };
  "/api/v1/profile": {
    get: {"operationId":"get_profile_api_v1_profile_get","tags":["profile"]};
    put: {"operationId":"update_profile_api_v1_profile_put","tags":["profile"]};
  };
  "/api/v1/profile/avatar": {
    delete: {"operationId":"delete_avatar_api_v1_profile_avatar_delete","tags":["profile"]};
    post: {"operationId":"upload_avatar_api_v1_profile_avatar_post","tags":["profile"]};
  };
  "/api/v1/projects": {
    get: {"operationId":"list_projects_api_v1_projects_get","tags":["projects"]};
    post: {"operationId":"create_project_api_v1_projects_post","tags":["projects"]};
  };
  "/api/v1/projects/{project_id}": {
    get: {"operationId":"get_project_api_v1_projects__project_id__get","tags":["projects"]};
  };
  "/api/v1/projects/{project_id}/members": {
    get: {"operationId":"list_project_members_api_v1_projects__project_id__members_get","tags":["projects"]};
  };
  "/api/v1/projects/{project_id}/members/{member_user_id}": {
    delete: {"operationId":"remove_project_member_api_v1_projects__project_id__members__member_user_id__delete","tags":["projects"]};
    put: {"operationId":"add_or_update_project_member_api_v1_projects__project_id__members__member_user_id__put","tags":["projects"]};
  };
  "/api/v1/projects/{project_id}/task-summary": {
    get: {"operationId":"get_project_task_summary_api_v1_projects__project_id__task_summary_get","tags":["projects"]};
  };
  "/api/v1/projects/{project_id}/tasks": {
    get: {"operationId":"list_project_tasks_api_v1_projects__project_id__tasks_get","tags":["projects"]};
    post: {"operationId":"create_project_task_api_v1_projects__project_id__tasks_post","tags":["projects"]};
  };
  "/api/v1/projects/{project_id}/tasks/{task_id}": {
    delete: {"operationId":"delete_project_task_api_v1_projects__project_id__tasks__task_id__delete","tags":["projects"]};
    patch: {"operationId":"update_project_task_api_v1_projects__project_id__tasks__task_id__patch","tags":["projects"]};
  };
  "/api/v1/projects/{project_id}/tasks/move": {
    put: {"operationId":"move_project_task_api_v1_projects__project_id__tasks_move_put","tags":["projects"]};
  };
  "/api/v1/rag/ask": {
    post: {"operationId":"ask_rag_api_v1_rag_ask_post","tags":["rag"]};
  };
  "/api/v1/rag/documents": {
    get: {"operationId":"list_documents_api_v1_rag_documents_get","tags":["rag"]};
  };
  "/api/v1/rag/documents/{document_id}": {
    delete: {"operationId":"delete_document_api_v1_rag_documents__document_id__delete","tags":["rag"]};
    get: {"operationId":"get_document_api_v1_rag_documents__document_id__get","tags":["rag"]};
  };
  "/api/v1/rag/documents/{document_id}/chunks": {
    get: {"operationId":"list_document_chunks_api_v1_rag_documents__document_id__chunks_get","tags":["rag"]};
  };
  "/api/v1/rag/documents/{document_id}/chunks/{chunk_id}/source": {
    get: {"operationId":"get_citation_source_api_v1_rag_documents__document_id__chunks__chunk_id__source_get","tags":["rag"]};
  };
  "/api/v1/rag/documents/{document_id}/index": {
    post: {"operationId":"index_document_api_v1_rag_documents__document_id__index_post","tags":["rag"]};
  };
  "/api/v1/rag/documents/upload": {
    post: {"operationId":"upload_document_api_v1_rag_documents_upload_post","tags":["rag"]};
  };
  "/api/v1/rag/jobs/{job_id}": {
    get: {"operationId":"get_job_api_v1_rag_jobs__job_id__get","tags":["rag"]};
  };
  "/api/v1/rag/queries": {
    get: {"operationId":"list_queries_api_v1_rag_queries_get","tags":["rag"]};
  };
  "/api/v1/rag/retrieve": {
    post: {"operationId":"retrieve_chunks_api_v1_rag_retrieve_post","tags":["rag"]};
  };
  "/api/v1/rag/retrieve/compare": {
    post: {"operationId":"compare_retrieval_api_v1_rag_retrieve_compare_post","tags":["rag"]};
  };
  "/api/v1/settings/config": {
    get: {"operationId":"get_config_settings_api_v1_settings_config_get","tags":["settings"]};
    put: {"operationId":"update_config_settings_api_v1_settings_config_put","tags":["settings"]};
  };
  "/api/v1/settings/database": {
    get: {"operationId":"list_database_settings_api_v1_settings_database_get","tags":["settings"]};
    post: {"operationId":"create_database_setting_api_v1_settings_database_post","tags":["settings"]};
  };
  "/api/v1/settings/database/{setting_id}": {
    delete: {"operationId":"delete_database_setting_api_v1_settings_database__setting_id__delete","tags":["settings"]};
    patch: {"operationId":"update_database_setting_api_v1_settings_database__setting_id__patch","tags":["settings"]};
  };
  "/api/v1/speech/jobs/{job_id}": {
    get: {"operationId":"get_speech_job_api_v1_speech_jobs__job_id__get","tags":["speech"]};
  };
  "/api/v1/speech/live/sessions": {
    post: {"operationId":"create_live_transcription_session_api_v1_speech_live_sessions_post","tags":["speech"]};
  };
  "/api/v1/speech/recordings": {
    get: {"operationId":"list_recordings_api_v1_speech_recordings_get","tags":["speech"]};
    post: {"operationId":"create_recording_api_v1_speech_recordings_post","tags":["speech"]};
  };
  "/api/v1/speech/recordings/{recording_id}": {
    delete: {"operationId":"delete_recording_api_v1_speech_recordings__recording_id__delete","tags":["speech"]};
    get: {"operationId":"get_recording_api_v1_speech_recordings__recording_id__get","tags":["speech"]};
  };
  "/api/v1/speech/recordings/{recording_id}/audio": {
    get: {"operationId":"get_recording_audio_api_v1_speech_recordings__recording_id__audio_get","tags":["speech"]};
  };
  "/api/v1/speech/recordings/{recording_id}/finalize": {
    post: {"operationId":"finalize_recording_api_v1_speech_recordings__recording_id__finalize_post","tags":["speech"]};
  };
  "/api/v1/speech/recordings/{recording_id}/segments": {
    get: {"operationId":"list_segments_api_v1_speech_recordings__recording_id__segments_get","tags":["speech"]};
    post: {"operationId":"upload_segment_api_v1_speech_recordings__recording_id__segments_post","tags":["speech"]};
  };
  "/api/v1/speech/transcriptions": {
    post: {"operationId":"transcribe_upload_api_v1_speech_transcriptions_post","tags":["speech"]};
  };
  "/api/v1/speech/transcripts/{transcript_id}": {
    get: {"operationId":"get_transcript_api_v1_speech_transcripts__transcript_id__get","tags":["speech"]};
    patch: {"operationId":"update_transcript_api_v1_speech_transcripts__transcript_id__patch","tags":["speech"]};
  };
  "/api/v1/speech/transcripts/{transcript_id}/reprocess": {
    post: {"operationId":"reprocess_transcript_api_v1_speech_transcripts__transcript_id__reprocess_post","tags":["speech"]};
  };
  "/api/v1/users/directory": {
    get: {"operationId":"list_directory_api_v1_users_directory_get","tags":["users"]};
  };
  "/api/v1/users/me": {
    get: {"operationId":"get_me_api_v1_users_me_get","tags":["users"]};
    patch: {"operationId":"update_me_api_v1_users_me_patch","tags":["users"]};
  };
  "/api/v1/users/me/password": {
    patch: {"operationId":"change_password_api_v1_users_me_password_patch","tags":["users"]};
  };
  "/api/v1/users/me/sessions": {
    get: {"operationId":"list_sessions_api_v1_users_me_sessions_get","tags":["users"]};
  };
  "/api/v1/users/me/sessions/{session_id}": {
    delete: {"operationId":"revoke_session_api_v1_users_me_sessions__session_id__delete","tags":["users"]};
  };
  "/health/live": {
    get: {"operationId":"live_health_live_get","tags":["health"]};
  };
  "/health/ready": {
    get: {"operationId":"ready_health_ready_get","tags":["health"]};
  };
  "/health/version": {
    get: {"operationId":"version_health_version_get","tags":["health"]};
  };
  "/health/workers": {
    get: {"operationId":"workers_health_workers_get","tags":["health"]};
  };
};

export type ActionProposalResponse = {
    "action_type": string;
    "analysis_version"?: number;
    "approved_at"?: string | null;
    "assignee_id"?: string | null;
    "description"?: string | null;
    "due_date"?: string | null;
    "evidence_json"?: Array<unknown>;
    "execution_ref"?: string | null;
    "id": string;
    "parameters_hash"?: string | null;
    "parameters_json"?: Record<string, unknown>;
    "priority": string;
    "requires_approval": boolean;
    "resolution_status"?: string;
    "revision"?: number;
    "status": string;
    "title": string;
    "transcript_version"?: number;
  };

export type AdminUserListResponse = {
    "items": Array<AdminUserResponse>;
    "page": number;
    "page_size": number;
    "total": number;
  };

export type AdminUserResponse = {
    "created_at": string;
    "email": string;
    "full_name": string | null;
    "id": string;
    "is_active": boolean;
    "is_admin": boolean;
    "is_verified": boolean;
    "mfa_enabled": boolean;
    "roles": Array<string>;
  };

export type AdminUserStatusUpdate = {
    "is_active": boolean;
  };

export type AgentRunRequest = {
    "agent_id"?: string;
    "document_ids"?: Array<string>;
    "project_id"?: string | null;
    "prompt_template_key"?: string | null;
    "prompt_version_id"?: string | null;
    "retrieval_query"?: string | null;
    "review_required"?: boolean;
    "run_id"?: string | null;
    "top_k"?: number;
    "user_message"?: string | null;
    "variables"?: Record<string, unknown>;
  };

export type AgentRunResponse = {
    "agent_id"?: string | null;
    "agent_run_id"?: string | null;
    "completed_at": string | null;
    "created_at": string;
    "degradation_reason"?: string | null;
    "error_message": string | null;
    "estimated_cost_micros": number;
    "id": string;
    "injection_chunks_filtered"?: number;
    "input_messages": Array<Record<string, unknown>>;
    "input_tokens": number;
    "latency_ms": number | null;
    "memory_degraded"?: boolean;
    "memory_run_id": string;
    "model_name": string;
    "output_json": Record<string, unknown> | null;
    "output_text": string | null;
    "output_tokens": number;
    "prompt_template_id": string | null;
    "prompt_version_id": string | null;
    "provider_key": string;
    "response_format": string;
    "retrieval_degraded"?: boolean;
    "retrieval_query": string | null;
    "retrieved_chunk_ids": Array<string>;
    "review_status": string;
    "status": string;
    "total_tokens": number;
    "variables": Record<string, unknown>;
  };

export type AiAgentDefinitionCreate = {
    "configuration"?: Record<string, unknown>;
    "instructions"?: string;
    "key": string;
    "max_cost_micros"?: number | null;
    "max_steps"?: number;
    "max_tokens"?: number;
    "max_tool_calls"?: number;
    "model_name": string;
    "name": string;
    "provider_key"?: string;
    "reviewed_mcp_fingerprints"?: Record<string, string> | null;
    "timeout_seconds"?: number;
    "tool_ids"?: Array<string>;
  };

export type AiAgentDefinitionResponse = {
    "created_at": string;
    "id": string;
    "instructions": string;
    "is_active": boolean;
    "key": string;
    "max_cost_micros": number | null;
    "max_steps": number;
    "max_tokens": number;
    "max_tool_calls": number;
    "model_name": string;
    "name": string;
    "provider_key": string;
    "timeout_seconds": number;
    "tool_ids": Array<string>;
    "updated_at": string;
    "version": number;
  };

export type AiAssistantCapabilities = {
    "action_approvals"?: boolean;
    "attachments"?: boolean;
    "default_intent_mode"?: string;
    "external_tools"?: boolean;
    "intent_modes": Array<AiAssistantIntentMode>;
    "orchestration_version"?: string;
  };

export type AiAssistantIntentMode = {
    "id": "auto" | "chat" | "documents" | "notes" | "actions" | "meeting";
    "label": string;
    "reason"?: string | null;
    "supported": boolean;
  };

export type AiChunkMatchResponse = {
    "chunk_id": string;
    "chunk_index": number;
    "content": string;
    "document_id": string;
    "document_title": string;
    "score": number;
  };

export type AiDocumentCreate = {
    "content": string;
    "content_type"?: string;
    "description"?: string | null;
    "metadata"?: Record<string, unknown>;
    "title": string;
  };

export type AiDocumentResponse = {
    "chunk_count": number;
    "content_type": string;
    "created_at": string;
    "description": string | null;
    "filename": string | null;
    "id": string;
    "ingestion_status": string;
    "metadata": Record<string, unknown>;
    "size_bytes": number;
    "title": string;
    "updated_at": string;
  };

export type AiEvaluationCaseCreate = {
    "document_ids"?: Array<string>;
    "expected_chunk_ids"?: Array<string>;
    "expected_output_json"?: Record<string, unknown> | null;
    "expected_output_text"?: string | null;
    "input_variables"?: Record<string, unknown>;
    "notes"?: string | null;
    "retrieval_query"?: string | null;
  };

export type AiEvaluationCaseResponse = {
    "created_at": string;
    "dataset_id": string;
    "document_ids": Array<string>;
    "expected_chunk_ids": Array<string>;
    "expected_output_json": Record<string, unknown> | null;
    "expected_output_text": string | null;
    "id": string;
    "input_variables": Record<string, unknown>;
    "notes": string | null;
    "retrieval_query": string | null;
  };

export type AiEvaluationDatasetCreate = {
    "description"?: string | null;
    "name": string;
  };

export type AiEvaluationDatasetResponse = {
    "created_at": string;
    "description": string | null;
    "id": string;
    "name": string;
    "updated_at": string;
  };

export type AiEvaluationDatasetUpdate = {
    "description"?: string | null;
    "name"?: string | null;
  };

export type AiEvaluationRunItemResponse = {
    "ai_run_id": string | null;
    "evaluation_case_id": string;
    "notes": string | null;
    "outcome": "passed" | "assertion_failed" | "errored" | "cancelled";
    "passed": boolean;
    "score": number;
  };

export type AiEvaluationRunRequest = {
    "prompt_version_id": string;
  };

export type AiEvaluationRunResponse = {
    "attempted_cases": number;
    "average_score": number;
    "cancelled_cases": number;
    "completed_at": string | null;
    "created_at": string;
    "dataset_id": string;
    "errored_cases": number;
    "id": string;
    "items"?: Array<AiEvaluationRunItemResponse>;
    "passed_cases": number;
    "prompt_version_id": string;
    "status": "queued" | "running" | "completed" | "partially_failed" | "failed" | "cancelled";
    "successful_cases": number;
    "total_cases": number;
  };

export type AiFeedbackCreate = {
    "comment"?: string | null;
    "corrected_output"?: string | null;
    "rating": -1 | 1;
  };

export type AiFeedbackResponse = {
    "comment": string | null;
    "corrected_output": string | null;
    "created_at": string;
    "id": string;
    "rating": number;
    "run_id": string;
    "user_id": string;
  };

export type AiModuleOverviewResponse = {
    "datasets": Array<AiEvaluationDatasetResponse>;
    "documents": Array<AiDocumentResponse>;
    "prompt_templates": Array<AiPromptTemplateResponse>;
    "providers": Array<AiProviderDescriptor>;
    "recent_runs": Array<AiRunResponse>;
  };

export type AiPageContext = {
    "document_ids"?: Array<string>;
    "include_page_context"?: boolean;
    "module"?: "dashboard" | "projects" | "calendar" | "ai" | "rag" | "memory" | "agent" | "observability" | "profile" | "notifications" | "admin" | "other";
    "project_id"?: string | null;
    "recording_id"?: string | null;
    "retrieval_mode"?: "auto" | "required" | "disabled";
    "route"?: string | null;
    "task_id"?: string | null;
    "transcript_id"?: string | null;
  };

export type AiPromptTemplateCreate = {
    "description"?: string | null;
    "key": string;
    "name": string;
  };

export type AiPromptTemplateResponse = {
    "active_version_id": string | null;
    "created_at": string;
    "description": string | null;
    "id": string;
    "is_active": boolean;
    "key": string;
    "name": string;
    "updated_at": string;
  };

export type AiPromptTemplateUpdate = {
    "active_version_id"?: string | null;
    "description"?: string | null;
    "is_active"?: boolean | null;
    "name"?: string | null;
  };

export type AiPromptVersionCreate = {
    "input_cost_per_million"?: number;
    "is_published"?: boolean;
    "model_name": string;
    "output_cost_per_million"?: number;
    "provider_key": string;
    "response_format"?: "text" | "json";
    "rollout_percentage"?: number;
    "system_prompt"?: string;
    "temperature"?: number;
    "user_prompt_template": string;
    "variable_definitions"?: Array<AiVariableDefinition>;
  };

export type AiPromptVersionResponse = {
    "created_at": string;
    "created_by_user_id": string | null;
    "id": string;
    "input_cost_per_million": number;
    "is_published": boolean;
    "model_name": string;
    "output_cost_per_million": number;
    "prompt_template_id": string;
    "provider_key": string;
    "response_format": string;
    "rollout_percentage": number;
    "system_prompt": string;
    "temperature": number;
    "user_prompt_template": string;
    "variable_definitions": Array<AiVariableDefinition>;
    "version_number": number;
  };

export type AiPromptVersionUpdate = {
    "input_cost_per_million"?: number | null;
    "is_published"?: boolean | null;
    "output_cost_per_million"?: number | null;
    "response_format"?: "text" | "json" | null;
    "rollout_percentage"?: number | null;
    "system_prompt"?: string | null;
    "temperature"?: number | null;
    "user_prompt_template"?: string | null;
    "variable_definitions"?: Array<AiVariableDefinition> | null;
  };

export type AiProviderDescriptor = {
    "available"?: boolean;
    "capabilities"?: Array<string>;
    "default_model"?: string | null;
    "key": string;
    "label": string;
    "supports_embeddings": boolean;
    "supports_generation": boolean;
  };

export type AiProviderTestResponse = {
    "api_mode"?: string | null;
    "configured_model_installed"?: boolean;
    "embedding_dimensions"?: number | null;
    "embedding_model_installed"?: boolean;
    "endpoint"?: string | null;
    "error"?: string | null;
    "latency_ms"?: number | null;
    "models"?: Array<string>;
    "provider_key": string;
    "reachable": boolean;
    "verified_at": string;
  };

export type AiRetrieveRequest = {
    "document_ids"?: Array<string>;
    "query": string;
    "top_k"?: number;
  };

export type AiReviewCreate = {
    "assigned_to_user_id"?: string | null;
  };

export type AiReviewDecision = {
    "corrected_output"?: string | null;
    "reviewer_notes"?: string | null;
    "status": "approved" | "rejected" | "changes_requested";
  };

export type AiReviewItemResponse = {
    "assigned_to_user_id": string | null;
    "corrected_output": string | null;
    "created_at": string;
    "id": string;
    "requested_by_user_id": string;
    "reviewed_by_user_id": string | null;
    "reviewer_notes": string | null;
    "run_id": string;
    "status": string;
    "updated_at": string;
  };

export type AiRunRequest = {
    "document_ids"?: Array<string>;
    "prompt_template_key"?: string | null;
    "prompt_version_id"?: string | null;
    "retrieval_query"?: string | null;
    "review_required"?: boolean;
    "top_k"?: number;
    "variables"?: Record<string, unknown>;
  };

export type AiRunResponse = {
    "agent_id"?: string | null;
    "agent_run_id"?: string | null;
    "completed_at": string | null;
    "created_at": string;
    "degradation_reason"?: string | null;
    "error_message": string | null;
    "estimated_cost_micros": number;
    "id": string;
    "injection_chunks_filtered"?: number;
    "input_messages": Array<Record<string, unknown>>;
    "input_tokens": number;
    "latency_ms": number | null;
    "memory_degraded"?: boolean;
    "model_name": string;
    "output_json": Record<string, unknown> | null;
    "output_text": string | null;
    "output_tokens": number;
    "prompt_template_id": string | null;
    "prompt_version_id": string | null;
    "provider_key": string;
    "response_format": string;
    "retrieval_degraded"?: boolean;
    "retrieval_query": string | null;
    "retrieved_chunk_ids": Array<string>;
    "review_status": string;
    "status": string;
    "total_tokens": number;
    "variables": Record<string, unknown>;
  };

export type AiStreamHistoryMessage = {
    "content": string;
    "page_context"?: AiPageContext | null;
    "retrieval_mode"?: "auto" | "required" | "disabled";
    "role": "user" | "assistant";
    "voice_source"?: AiVoiceSource | null;
    "voice_sources"?: Array<AiVoiceSource>;
  };

export type AiStreamRequest = {
    "client_request_id"?: string | null;
    "conversation_id"?: string | null;
    "history"?: Array<AiStreamHistoryMessage>;
    "locale"?: string | null;
    "max_output_tokens"?: number | null;
    "mcp_connection_id"?: string | null;
    "model"?: string | null;
    "page_context"?: AiPageContext | null;
    "provider_key"?: string | null;
    "response_format"?: "text" | "json";
    "retrieval_mode"?: "auto" | "required" | "disabled";
    "source"?: "text" | "voice";
    "temperature"?: number;
    "timezone"?: string | null;
    "tools"?: Array<AiToolDefinition>;
    "user_prompt": string;
    "voice_source"?: AiVoiceSource | null;
    "voice_sources"?: Array<AiVoiceSource>;
  };

export type AiToolDefinition = {
    "description"?: string;
    "name": string;
    "parameters"?: Record<string, unknown>;
  };

export type AiVariableDefinition = {
    "description"?: string | null;
    "name": string;
    "required"?: boolean;
  };

export type AiVoiceSource = {
    "recording_id": string;
    "transcript_id": string;
  };

export type AiWorkflowRunCreate = {
    "definition_id": string;
    "idempotency_key": string;
    "user_message": string;
  };

export type AiWorkflowRunResponse = {
    "agent_definition_id": string;
    "cancellation_requested": boolean;
    "checkpoint": Record<string, unknown>;
    "completed_at": string | null;
    "created_at": string;
    "current_step": number;
    "estimated_cost_micros": number;
    "id": string;
    "input_tokens": number;
    "last_error": string | null;
    "output_tokens": number;
    "state": Record<string, unknown>;
    "status": string;
    "tenant_id": string;
    "updated_at": string;
    "user_id": string;
  };

export type AnalyzeResponse = {
    "actions"?: Array<ActionProposalResponse>;
    "analysis_run_id"?: string | null;
    "analysis_status"?: string | null;
    "commitments"?: Array<ActionProposalResponse>;
    "decisions"?: Array<DecisionResponse>;
    "meeting_id": string;
    "open_questions"?: Array<string>;
    "risks"?: Array<string>;
    "summary": string;
  };

export type ApiKeyCreateRequest = {
    "expires_at"?: string | null;
    "name": string;
    "rate_limit_per_minute"?: number;
    "scopes"?: Array<string>;
  };

export type ApiKeyCreateResponse = {
    "created_at": string;
    "expires_at": string | null;
    "id": string;
    "key_prefix": string;
    "last_used_at": string | null;
    "name": string;
    "plaintext_key": string;
    "rate_limit_per_minute": number;
    "revoked_at": string | null;
    "scopes": Array<string>;
  };

export type ApiKeyResponse = {
    "created_at": string;
    "expires_at": string | null;
    "id": string;
    "key_prefix": string;
    "last_used_at": string | null;
    "name": string;
    "rate_limit_per_minute": number;
    "revoked_at": string | null;
    "scopes": Array<string>;
  };

export type ApiKeyRotateRequest = {
    "expires_at"?: string | null;
    "rate_limit_per_minute"?: number;
  };

export type ApproveActionsRequest = {
    "action_ids"?: Array<string>;
    "expected_revisions"?: Record<string, number> | null;
  };

export type AskMeetingRequest = {
    "question": string;
  };

export type AskMeetingResponse = {
    "answer": string;
    "citations"?: Array<Record<string, unknown>>;
    "mode"?: "grounded_answer" | "excerpts" | "no_evidence" | "degraded";
  };

export type AssistantApprovalDecision = {
    "approved": boolean;
  };

export type AssistantApprovalPreview = {
    "approval_id": string;
    "expires_at": string;
    "parameters": Record<string, unknown>;
    "run_id": string;
    "tool_identifier": string;
    "tool_version": number;
  };

export type AssistantApprovalResponse = {
    "approval_id": string;
    "error_code"?: string | null;
    "output_text"?: string | null;
    "receipts"?: Array<Record<string, unknown>>;
    "revision"?: number | null;
    "run_id": string;
    "sources"?: Array<Record<string, unknown>>;
    "status": string;
  };

export type AudioAssetResponse = {
    "channels"?: number | null;
    "codec"?: string | null;
    "content_type": string;
    "created_at": string;
    "duration_ms"?: number | null;
    "id": string;
    "sample_rate"?: number | null;
    "sequence": number;
    "sha256": string;
    "size_bytes": number;
    "track_id": string;
  };

export type AuditLogResponse = {
    "action": string;
    "created_at": string;
    "id": string;
    "ip_address": string | null;
    "resource_id": string | null;
    "resource_type": string | null;
    "user_id": string | null;
  };

export type AuditPage = {
    "items": Array<AuditView>;
    "next_cursor"?: string | null;
  };

export type AuditView = {
    "action": string;
    "created_at": string;
    "metadata": Record<string, unknown>;
  };

export type AuthSessionResponse = {
    "user": AuthUserResponse;
  };

export type AuthUserResponse = {
    "email": string;
    "full_name": string | null;
    "id": string;
    "is_admin"?: boolean;
    "is_verified": boolean;
    "mfa_enabled"?: boolean;
  };

export type backend__modules__messaging__schemas__JobResponse = {
    "binding_id"?: string | null;
    "created_at": string;
    "delivered_at"?: string | null;
    "delivery_status"?: string | null;
    "direction": "inbound" | "outbound";
    "error": string | null;
    "id": string;
    "installation_id"?: string | null;
    "parent_job_id"?: string | null;
    "provider": "telegram" | "whatsapp";
    "provider_accepted_at"?: string | null;
    "provider_message_id"?: string | null;
    "read_at"?: string | null;
    "reply": string | null;
    "status": "pending" | "generating" | "ready_to_send" | "sending" | "accepted" | "failed" | "uncertain" | "cancelled";
    "text": string;
  };

export type backend__modules__speech__schemas__JobResponse = {
    "attempts": number;
    "created_at": string;
    "error_code"?: string | null;
    "finished_at"?: string | null;
    "id": string;
    "job_type": string;
    "recording_id": string;
    "result_json"?: Record<string, unknown>;
    "started_at"?: string | null;
    "status": string;
  };

export type Body_transcribe_audio_api_v1_ai_audio_transcriptions_post = {
    "file": string;
  };

export type Body_transcribe_upload_api_v1_speech_transcriptions_post = {
    "file": string;
    "mode"?: string;
    "persist_audio"?: boolean | null;
    "persist_transcript"?: boolean | null;
    "processing_policy"?: "local_only" | "hybrid" | "cloud_allowed" | null;
  };

export type Body_upload_avatar_api_v1_profile_avatar_post = {
    "file": string;
  };

export type Body_upload_document_api_v1_ai_documents_upload_post = {
    "description"?: string | null;
    "file": string;
  };

export type Body_upload_document_api_v1_rag_documents_upload_post = {
    "file": string;
    "project_id"?: string | null;
  };

export type Body_upload_segment_api_v1_speech_recordings__recording_id__segments_post = {
    "file": string;
    "sequence"?: number;
    "track_id"?: string;
  };

export type CalendarItemCreate = {
    "assignee_id"?: string | null;
    "date": string;
    "description"?: string | null;
    "end_time"?: string | null;
    "priority"?: "low" | "medium" | "high" | "urgent" | null;
    "project_id"?: string | null;
    "start_time"?: string | null;
    "title": string;
    "type": "event" | "appointment" | "task";
  };

export type CalendarItemResponse = {
    "created_at": string;
    "date": string;
    "description": string | null;
    "end_time"?: string | null;
    "id": string;
    "priority"?: "low" | "medium" | "high" | "urgent" | null;
    "project_id"?: string | null;
    "project_name"?: string | null;
    "source": "planner" | "task";
    "start_time"?: string | null;
    "status"?: "backlog" | "todo" | "in_progress" | "review" | "done" | null;
    "title": string;
    "type": "event" | "appointment" | "task";
  };

export type CapabilityManifestResponse = {
    "background_workers": Array<string>;
    "build_included": boolean;
    "configuration_requirements": Array<string>;
    "database_dependencies": Array<string>;
    "default_feature_flags": Array<string>;
    "dependencies": Array<string>;
    "deployment_enabled": boolean;
    "description": string;
    "health_checks": Array<string>;
    "identifier": string;
    "label": string;
    "optional_integrations": Array<string>;
    "required_permissions": Array<string>;
    "runtime_enabled": boolean;
    "user_visible": boolean;
  };

export type Channel = {
    "address_hint"?: string | null;
    "binding_id"?: string | null;
    "configured": boolean;
    "delivery_allowed"?: boolean;
    "installation_health"?: string | null;
    "installation_hint"?: string | null;
    "installation_id"?: string | null;
    "installation_last_checked_at"?: string | null;
    "installation_last_webhook_at"?: string | null;
    "installation_operation_status"?: string | null;
    "installation_webhook_stale"?: boolean;
    "installation_webhook_status"?: string | null;
    "installations"?: Array<InstallationOption>;
    "last_inbound_at"?: string | null;
    "link_status"?: string;
    "linked": boolean;
    "provider": "telegram" | "whatsapp";
    "window_open"?: boolean | null;
  };

export type ConfigEntryResponse = {
    "description"?: string | null;
    "is_custom"?: boolean;
    "is_secret"?: boolean;
    "key": string;
    "requires_restart"?: boolean;
    "value": string;
    "value_type": string;
  };

export type ConfigEntryUpdate = {
    "key": string;
    "value"?: string;
  };

export type ConfigSettingsResponse = {
    "items": Array<ConfigEntryResponse>;
    "notice": string;
  };

export type ConfigSettingsUpdateRequest = {
    "items": Array<ConfigEntryUpdate>;
  };

export type ConnectionPage = {
    "items": Array<ConnectionView>;
    "next_cursor"?: string | null;
  };

export type ConnectionView = {
    "available": boolean;
    "discovered_at": string | null;
    "error_code"?: string | null;
    "generation": number;
    "granted_scopes"?: Array<string>;
    "id": string;
    "label"?: string | null;
    "last_checked_at": string | null;
    "owner_scope"?: "personal" | "organization";
    "server_name": string;
    "status": string;
    "tools": Array<ToolView>;
  };

export type ConnectRequest = {
    "bearer_token"?: string | null;
    "label"?: string | null;
    "reconnect_connection_id"?: string | null;
    "server_name": string;
  };

export type CredentialUpdateRequest = {
    "bearer_token"?: string | null;
  };

export type DatabaseSettingCreate = {
    "description"?: string | null;
    "key": string;
    "value"?: string;
  };

export type DatabaseSettingResponse = {
    "description": string | null;
    "id": string;
    "key": string;
    "updated_at": string;
    "value": string;
  };

export type DatabaseSettingUpdate = {
    "description"?: string | null;
    "value"?: string | null;
  };

export type DecisionResponse = {
    "analysis_version"?: number;
    "created_at": string;
    "evidence_json"?: Array<unknown>;
    "id": string;
    "rationale"?: string | null;
    "status": string;
    "title": string;
  };

export type DiscoveredTool = {
    "approved"?: boolean;
    "description": string;
    "fingerprint"?: string | null;
    "input_schema": Record<string, unknown>;
    "name": string;
    "output_schema"?: Record<string, unknown> | null;
  };

export type EffectiveFeatureFlagResponse = {
    "description": string | null;
    "effective_enabled": boolean;
    "id": string;
    "is_enabled": boolean;
    "key": string;
    "module_key": string | null;
    "name": string;
    "rollout_percentage": number;
    "updated_at": string;
  };

export type EmailTemplateCreate = {
    "html_template": string;
    "is_active"?: boolean;
    "key": string;
    "name": string;
    "subject_template": string;
    "text_template"?: string | null;
  };

export type EmailTemplateResponse = {
    "html_template": string;
    "id": string;
    "is_active": boolean;
    "key": string;
    "name": string;
    "subject_template": string;
    "text_template": string | null;
    "updated_at": string;
  };

export type EmailTemplateUpdate = {
    "html_template"?: string | null;
    "is_active"?: boolean | null;
    "name"?: string | null;
    "subject_template"?: string | null;
    "text_template"?: string | null;
  };

export type EntitlementResponse = {
    "enabled": boolean;
    "key": string;
  };

export type ExecuteActionsRequest = {
    "action_ids"?: Array<string>;
    "expected_revisions"?: Record<string, number> | null;
    "idempotency_key"?: string | null;
  };

export type ExecuteActionsResponse = {
    "executed"?: Array<ActionProposalResponse>;
    "failed"?: Array<string>;
    "outcomes"?: Array<MeetingActionOutcome>;
    "skipped"?: Array<string>;
  };

export type FailureCount = {
    "code": "delivery_unconfirmed" | "delivery_timeout" | "invalid_provider_config" | "invalid_provider_response" | "invalid_recipient" | "provider_auth_failed" | "provider_disabled" | "provider_rate_limited" | "provider_rejected" | "provider_timeout" | "provider_unavailable" | "channel_unavailable" | "processing_policy_blocked" | "local_ai_unavailable" | "local_prompt_missing" | "ai_timeout" | "ai_execution_failed" | "empty_message" | "empty_ai_response" | "queue_age_exceeded" | "link_revoked" | "credentials_rotated" | "installation_revoked" | "provider_delivery_failed" | "retry_after_exceeds_queue_age" | "other";
    "count": number;
  };

export type FeatureFlagCreate = {
    "description"?: string | null;
    "is_enabled"?: boolean;
    "key": string;
    "module_key"?: string | null;
    "name": string;
    "rollout_percentage"?: number;
  };

export type FeatureFlagResponse = {
    "description": string | null;
    "id": string;
    "is_enabled": boolean;
    "key": string;
    "module_key": string | null;
    "name": string;
    "rollout_percentage": number;
    "updated_at": string;
  };

export type FeatureFlagUpdate = {
    "description"?: string | null;
    "is_enabled"?: boolean | null;
    "module_key"?: string | null;
    "name"?: string | null;
    "rollout_percentage"?: number | null;
  };

export type FinalizeResponse = {
    "job_id"?: string | null;
    "job_status"?: string | null;
    "recording": RecordingResponse;
    "transcript"?: TranscriptResponse | null;
  };

export type ForgotPasswordRequest = {
    "email": string;
  };

export type GenericMessageResponse = {
    "detail": string;
  };

export type HTTPValidationError = {
    "detail"?: Array<ValidationError>;
  };

export type IngestionResult = {
    "accepted": number;
    "duplicates": number;
    "ignored": number;
    "invalid": number;
    "receipts": number;
    "throttled": number;
  };

export type InstallationCreate = {
    "allow_text"?: boolean;
    "label"?: string;
    "organization_id"?: string | null;
    "project_id"?: string | null;
    "provider": "telegram" | "whatsapp";
    "scope"?: "deployment" | "personal" | "organization";
    "telegram_bot_username"?: string | null;
    "telegram_token"?: string | null;
    "telegram_webhook_secret"?: string | null;
    "whatsapp_app_secret"?: string | null;
    "whatsapp_display_number"?: string | null;
    "whatsapp_graph_version"?: string | null;
    "whatsapp_phone_id"?: string | null;
    "whatsapp_token"?: string | null;
    "whatsapp_verify_token"?: string | null;
  };

export type InstallationOption = {
    "id": string;
    "label": string;
  };

export type InstallationRotate = {
    "expected_generation"?: number | null;
    "telegram_token"?: string | null;
    "telegram_webhook_secret"?: string | null;
    "whatsapp_app_secret"?: string | null;
    "whatsapp_display_number"?: string | null;
    "whatsapp_graph_version"?: string | null;
    "whatsapp_phone_id"?: string | null;
    "whatsapp_token"?: string | null;
    "whatsapp_verify_token"?: string | null;
  };

export type InstallationTestResult = {
    "error_code"?: string | null;
    "healthy": boolean;
  };

export type InstallationView = {
    "allow_text"?: boolean;
    "callback_url"?: string | null;
    "created_at": string;
    "error_code"?: string | null;
    "generation": number;
    "health_status": string;
    "id": string;
    "label": string;
    "last_checked_at"?: string | null;
    "last_webhook_at"?: string | null;
    "operation_error"?: string | null;
    "operation_status"?: string | null;
    "organization_id"?: string | null;
    "project_id"?: string | null;
    "provider": "telegram" | "whatsapp";
    "remote_account_hint"?: string | null;
    "scope"?: "deployment" | "personal" | "organization";
    "status": string;
    "webhook_observed_generation"?: number | null;
    "webhook_path": string;
    "webhook_secret_configured": boolean;
    "webhook_status"?: string;
  };

export type LiveSessionCreate = {
    "mode"?: "dictation" | "chat" | "note" | "meeting";
    "processing_policy"?: "local_only" | "hybrid" | "cloud_allowed" | null;
    "recording_id"?: string | null;
  };

export type LiveSessionResponse = {
    "expires_in": number;
    "session_id": string;
    "websocket_path": string;
  };

export type MeetingAbortRequest = {
    "delete_audio"?: boolean;
  };

export type MeetingActionOutcome = {
    "action_id": string;
    "error_code"?: string | null;
    "execution_ref"?: string | null;
    "retryable"?: boolean;
    "status": "executed" | "already_executed" | "running" | "failed" | "unknown" | "requires_review";
  };

export type MeetingActionUpdate = {
    "assignee_id"?: string | null;
    "description"?: string | null;
    "due_date"?: string | null;
    "expected_revision": number;
    "priority"?: string | null;
    "reviewed"?: boolean;
    "title"?: string | null;
  };

export type MeetingAnalysisRunResponse = {
    "attempts"?: number;
    "completed_at"?: string | null;
    "completed_chunks": number;
    "created_at": string;
    "error_message"?: string | null;
    "id": string;
    "meeting_id": string;
    "stage": string;
    "started_at"?: string | null;
    "status": string;
    "total_chunks": number;
    "transcript_version"?: number;
  };

export type MeetingCreate = {
    "language"?: string | null;
    "metadata"?: Record<string, unknown>;
    "project_id"?: string | null;
    "recording_id"?: string | null;
    "timezone"?: string | null;
    "title"?: string;
  };

export type MeetingDetail = {
    "actions"?: Array<ActionProposalResponse>;
    "created_at": string;
    "decisions"?: Array<DecisionResponse>;
    "ended_at"?: string | null;
    "id": string;
    "language"?: string | null;
    "participants"?: Array<ParticipantResponse>;
    "project_id"?: string | null;
    "recording_id"?: string | null;
    "started_at"?: string | null;
    "status": string;
    "summary"?: string | null;
    "timezone"?: string | null;
    "title": string;
    "unresolved_commitments"?: Array<Record<string, unknown>>;
  };

export type MeetingListResponse = {
    "items": Array<MeetingResponse>;
    "total": number;
  };

export type MeetingResponse = {
    "created_at": string;
    "ended_at"?: string | null;
    "id": string;
    "language"?: string | null;
    "project_id"?: string | null;
    "recording_id"?: string | null;
    "started_at"?: string | null;
    "status": string;
    "summary"?: string | null;
    "timezone"?: string | null;
    "title": string;
  };

export type MeetingStartRequest = {
    "consent_acknowledged"?: boolean;
  };

export type MeetingTranscriptPatch = {
    "expected_transcript_version": number;
    "segments"?: Array<TranscriptSegmentEdit>;
    "text"?: string | null;
  };

export type MemoryAuditLogResponse = {
    "agent_id": string | null;
    "created_at": string;
    "external_memory_id": string | null;
    "id": string;
    "memory_level": string | null;
    "memory_type": string | null;
    "operation": string;
    "project_id": string | null;
    "run_id": string | null;
    "source_ref": string | null;
    "user_id": string | null;
  };

export type MemoryConfirmationRequest = {
    "consent_status": string;
  };

export type MemoryCorrectionRequest = {
    "content": string;
    "reason": string;
  };

export type MemoryDeleteAllRequest = {
    "reason"?: string;
  };

export type MemoryDeleteAllResponse = {
    "deleted": number;
  };

export type MemoryForgetRequest = {
    "reason": string;
  };

export type MemoryItemResponse = {
    "channel_ranks"?: Record<string, number>;
    "content": string;
    "content_available"?: boolean;
    "created_at"?: string | null;
    "fusion_score"?: number;
    "id": string;
    "metadata": MemoryMetadataResponse;
    "ranking_score"?: number | null;
    "registry_id"?: string | null;
    "relevance_score"?: number;
    "review_expires_at"?: string | null;
    "score"?: number | null;
    "score_kind"?: "similarity" | "relevance" | "cosine_similarity" | "cosine_distance" | "opaque";
    "status"?: MemoryStatus;
    "superseded_by"?: string | null;
    "updated_at"?: string | null;
  };

export type MemoryLevel = "session" | "user" | "agent" | "project" | "episodic";

export type MemoryMetadataResponse = {
    "agent_id": string;
    "confidence"?: number;
    "consent_status"?: string | null;
    "created_at"?: string | null;
    "entities"?: Array<string>;
    "expires_at"?: string | null;
    "importance"?: number;
    "last_confirmed_at"?: string | null;
    "last_seen_at"?: string | null;
    "memory_level": MemoryLevel;
    "memory_type": MemoryType;
    "occurred_at"?: string | null;
    "privacy"?: MemoryPrivacy;
    "project_id"?: string | null;
    "provenance"?: Record<string, unknown>;
    "run_id"?: string | null;
    "scope"?: string | null;
    "source": string;
    "source_ref"?: string | null;
    "user_id": string;
    "valid_from"?: string | null;
    "version"?: number;
  };

export type MemoryPrivacy = "normal" | "sensitive" | "do_not_store";

export type MemorySearchRequestBody = {
    "agent_id"?: string;
    "limit"?: number;
    "memory_levels"?: Array<MemoryLevel> | null;
    "project_id"?: string | null;
    "query": string;
    "run_id"?: string | null;
  };

export type MemoryStatus = "candidate" | "pending_confirmation" | "active" | "superseded" | "archived" | "expired" | "deleted" | "quarantined" | "rejected" | "confirming" | "approval_uncertain" | "delete_pending" | "corrected";

export type MemoryType = "semantic" | "episodic" | "procedural" | "preference" | "decision" | "project" | "fact" | "goal" | "skill_level" | "instruction" | "warning" | "task_state" | "project_context" | "event";

export type MemoryVersionResponse = {
    "actor_user_id"?: string | null;
    "changed_at"?: string | null;
    "evidence"?: Array<Record<string, unknown>>;
    "memory": MemoryItemResponse;
    "operation": "add" | "update";
    "previous_registry_id"?: string | null;
    "reason"?: string | null;
  };

export type MemoryWriteRequest = {
    "agent_id"?: string;
    "confidence"?: number;
    "consent_status"?: string;
    "content": string;
    "expires_at"?: string | null;
    "memory_level": MemoryLevel;
    "memory_type"?: MemoryType | null;
    "metadata"?: Record<string, unknown>;
    "occurred_at"?: string | null;
    "privacy"?: MemoryPrivacy;
    "project_id"?: string | null;
    "retention_days"?: number | null;
    "run_id"?: string | null;
    "source"?: string;
    "source_ref"?: null;
    "valid_from"?: string | null;
  };

export type MemoryWriteResponse = {
    "accepted": boolean;
    "memory_id": string;
    "memory_level": MemoryLevel;
    "memory_type": MemoryType;
    "registry_id"?: string | null;
    "rejection_reason"?: string | null;
    "status"?: MemoryStatus;
  };

export type MessagePage = {
    "items": Array<backend__modules__messaging__schemas__JobResponse>;
    "next_cursor"?: string | null;
  };

export type MessagingHealth = {
    "cancel_enabled"?: boolean;
    "degraded_reasons"?: Array<string>;
    "enabled": boolean;
    "installations": number;
    "local_inference_ready"?: boolean;
    "oldest_queue_seconds"?: number;
    "processing_policy_allowed"?: boolean;
    "providers"?: Array<ProviderHealth>;
    "resend_enabled"?: boolean;
    "whatsapp_rollout_acknowledged"?: boolean;
    "worker_healthy": boolean;
  };

export type MetricsResponse = {
    "active_users": number;
    "total_notifications": number;
    "total_users": number;
    "verified_users": number;
  };

export type MfaDisableRequest = {
    "code": string;
  };

export type MfaEnableResponse = {
    "provisioning_uri": string;
    "secret": string;
  };

export type MfaVerifyRequest = {
    "code": string;
  };

export type ModuleCatalogItem = {
    "description": string;
    "enabled": boolean;
    "key": string;
    "label": string;
    "user_visible": boolean;
  };

export type ModulePackResponse = {
    "description": string;
    "key": string;
    "label": string;
    "modules": Array<string>;
  };

export type NoteActionsResponse = {
    "actions"?: Array<ProposedAction>;
    "note_id": string;
  };

export type NoteClassifyResponse = {
    "category": string;
    "confidence": number;
    "note_id": string;
    "tags"?: Array<string>;
  };

export type NoteCreate = {
    "body"?: string;
    "category"?: "idea" | "task" | "project" | "bug" | "reminder" | "research" | "journal" | "meeting" | "content" | "prompt" | null;
    "conversation_id"?: string | null;
    "project_id"?: string | null;
    "recording_id"?: string | null;
    "tags"?: Array<string>;
    "title"?: string | null;
    "transcript_id"?: string | null;
  };

export type NoteDetail = {
    "body": string;
    "category": string;
    "conversation_id"?: string | null;
    "created_at": string;
    "id": string;
    "project_id"?: string | null;
    "recording_id"?: string | null;
    "status": string;
    "summary"?: string | null;
    "tags"?: Array<string>;
    "title": string;
    "transcript_id"?: string | null;
    "updated_at": string;
    "versions"?: Array<NoteVersionResponse>;
  };

export type NoteEnrichmentResponse = {
    "category": string;
    "improved_text": string;
    "key_points"?: Array<string>;
    "note_id": string;
    "source": "llm" | "fallback";
    "suggested_actions"?: Array<string>;
    "summary": string;
    "tags"?: Array<string>;
    "title": string;
  };

export type NoteListResponse = {
    "items": Array<NoteResponse>;
    "total": number;
  };

export type NoteResponse = {
    "body": string;
    "category": string;
    "conversation_id"?: string | null;
    "created_at": string;
    "id": string;
    "project_id"?: string | null;
    "recording_id"?: string | null;
    "status": string;
    "summary"?: string | null;
    "tags"?: Array<string>;
    "title": string;
    "transcript_id"?: string | null;
    "updated_at": string;
  };

export type NoteTransformRequest = {
    "persist"?: boolean;
    "style"?: "organized" | "improved" | "summary" | "outline";
  };

export type NoteTransformResponse = {
    "content": string;
    "note_id": string;
    "version"?: NoteVersionResponse | null;
  };

export type NoteUpdate = {
    "body"?: string | null;
    "category"?: "idea" | "task" | "project" | "bug" | "reminder" | "research" | "journal" | "meeting" | "content" | "prompt" | null;
    "project_id"?: string | null;
    "status"?: "active" | "archived" | null;
    "tags"?: Array<string> | null;
    "title"?: string | null;
  };

export type NoteVersionResponse = {
    "content": string;
    "created_at": string;
    "created_by_user_id"?: string | null;
    "id": string;
    "kind": string;
    "version": number;
  };

export type NotificationPreferenceResponse = {
    "email_enabled": boolean;
    "locale": string;
    "marketing_enabled": boolean;
    "push_enabled": boolean;
  };

export type NotificationPreferenceUpdate = {
    "email_enabled"?: boolean | null;
    "locale"?: string | null;
    "marketing_enabled"?: boolean | null;
    "push_enabled"?: boolean | null;
  };

export type NotificationResponse = {
    "body": string | null;
    "created_at": string;
    "id": string;
    "is_read": boolean;
    "title": string;
    "type": string;
  };

export type ObservabilityDashboards = {
    "api": ObservabilityToolLink;
    "application_overview": ObservabilityToolLink;
    "cache": ObservabilityToolLink;
    "database": ObservabilityToolLink;
    "errors": ObservabilityToolLink;
    "frontend": ObservabilityToolLink;
    "scheduled_tasks": ObservabilityToolLink;
    "workers": ObservabilityToolLink;
  };

export type ObservabilityLinks = {
    "dashboards": ObservabilityDashboards;
    "grafana_base_url": ObservabilityToolLink;
    "prometheus_url": ObservabilityToolLink;
    "tempo_explore_url": ObservabilityToolLink;
  };

export type ObservabilityStatus = {
    "api": ObservabilityStatusItem;
    "background_jobs": ObservabilityStatusItem;
    "cache": ObservabilityStatusItem;
    "database": ObservabilityStatusItem;
    "error_rate": ObservabilityStatusItem;
    "frontend": ObservabilityStatusItem;
    "grafana": ObservabilityStatusItem;
    "prometheus": ObservabilityStatusItem;
    "request_latency": ObservabilityStatusItem;
    "tempo": ObservabilityStatusItem;
    "workers": ObservabilityStatusItem;
  };

export type ObservabilityStatusItem = {
    "detail": string;
    "last_checked_at"?: string | null;
    "queue_depth"?: number | null;
    "status": "healthy" | "degraded" | "down" | "unknown" | "not_configured";
    "url"?: string | null;
    "value"?: string | null;
  };

export type ObservabilityToolLink = {
    "allowed": boolean;
    "configured": boolean;
    "url": string | null;
  };

export type OrganizationCreate = {
    "name": string;
    "slug": string;
  };

export type OrganizationMemberCreate = {
    "role"?: "admin" | "member";
    "user_id": string;
  };

export type OrganizationMemberResponse = {
    "email": string;
    "full_name": string | null;
    "role": "owner" | "admin" | "member";
    "user_id": string;
  };

export type OrganizationPolicyUpdate = {
    "processing_policy": "local_only" | "hybrid" | "cloud_allowed";
  };

export type OrganizationResponse = {
    "created_at": string;
    "id": string;
    "name": string;
    "owner_id": string;
    "processing_policy": "local_only" | "hybrid" | "cloud_allowed";
    "slug": string;
  };

export type PaginatedResponse_AgentRunResponse_ = {
    "items": Array<AgentRunResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_AiDocumentResponse_ = {
    "items": Array<AiDocumentResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_AiEvaluationCaseResponse_ = {
    "items": Array<AiEvaluationCaseResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_AiEvaluationDatasetResponse_ = {
    "items": Array<AiEvaluationDatasetResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_AiEvaluationRunResponse_ = {
    "items": Array<AiEvaluationRunResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_AiFeedbackResponse_ = {
    "items": Array<AiFeedbackResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_AiPromptTemplateResponse_ = {
    "items": Array<AiPromptTemplateResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_AiPromptVersionResponse_ = {
    "items": Array<AiPromptVersionResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_AiReviewItemResponse_ = {
    "items": Array<AiReviewItemResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_AiRunResponse_ = {
    "items": Array<AiRunResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_ApiKeyResponse_ = {
    "items": Array<ApiKeyResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_MemoryAuditLogResponse_ = {
    "items": Array<MemoryAuditLogResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_MemoryItemResponse_ = {
    "items": Array<MemoryItemResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_NotificationResponse_ = {
    "items": Array<NotificationResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_ProjectResponse_ = {
    "items": Array<ProjectResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_ProjectTaskResponse_ = {
    "items": Array<ProjectTaskResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_RagChunkResponse_ = {
    "items": Array<RagChunkResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_RagDocumentResponse_ = {
    "items": Array<RagDocumentResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_RagQueryResponse_ = {
    "items": Array<RagQueryResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_UserDirectoryResponse_ = {
    "items": Array<UserDirectoryResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_WebhookEndpointResponse_ = {
    "items": Array<WebhookEndpointResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PairRequest = {
    "installation_id"?: string | null;
    "provider": "telegram" | "whatsapp";
  };

export type PairResponse = {
    "command": string;
    "destination": string;
    "expires_at": string;
    "pair_id": string;
  };

export type PairView = {
    "expires_at": string;
    "pair_id": string;
    "provider": "telegram" | "whatsapp";
    "remote_address_hint"?: string | null;
    "remote_name"?: string | null;
    "status": "pending" | "pending_confirmation" | "consumed" | "expired" | "cancelled";
  };

export type ParticipantCreate = {
    "display_name": string;
    "identity_verified"?: boolean;
    "role"?: string;
    "speaker_label": string;
    "user_id"?: string | null;
  };

export type ParticipantResponse = {
    "display_name": string;
    "id": string;
    "identity_verified"?: boolean;
    "mapping_source"?: string | null;
    "role": string;
    "speaker_label": string;
    "user_id"?: string | null;
  };

export type PasswordChangeRequest = {
    "current_password": string;
    "new_password": string;
  };

export type PlatformConfigResponse = {
    "app_name": string;
    "available_features"?: Array<string>;
    "available_module_packs": Array<ModulePackResponse>;
    "capabilities"?: Array<CapabilityManifestResponse>;
    "core_domain_plural": string;
    "core_domain_singular": string;
    "enabled_modules": Array<string>;
    "mfa_enabled"?: boolean;
    "module_catalog": Array<ModuleCatalogItem>;
    "module_overrides": Record<string, boolean>;
    "module_pack": string;
    "speech"?: SpeechMetadataResponse | null;
  };

export type PlatformConfigUpdateRequest = {
    "app_name"?: string | null;
    "core_domain_plural"?: string | null;
    "core_domain_singular"?: string | null;
    "mfa_enabled"?: boolean | null;
    "module_overrides"?: Record<string, boolean> | null;
    "module_pack"?: string | null;
  };

export type PlatformMetadataResponse = {
    "app_name": string;
    "available_features"?: Array<string>;
    "available_module_packs": Array<ModulePackResponse>;
    "capabilities"?: Array<CapabilityManifestResponse>;
    "core_domain_plural": string;
    "core_domain_singular": string;
    "enabled_modules": Array<string>;
    "mfa_enabled"?: boolean;
    "module_catalog": Array<ModuleCatalogItem>;
    "module_pack": string;
    "speech"?: SpeechMetadataResponse | null;
  };

export type ProblemDetails = {
    "correlation_id"?: unknown;
    "detail": string;
    "errors"?: Array<Record<string, unknown>>;
    "instance"?: unknown;
    "status": number;
    "title": string;
    "type": string;
  };

export type ProfileResponse = {
    "avatar_url": string | null;
    "bio": string | null;
    "location": string | null;
    "user_id": string;
    "website": string | null;
  };

export type ProfileUpdate = {
    "bio"?: string | null;
    "location"?: string | null;
    "website"?: string | null;
  };

export type ProjectCreate = {
    "description"?: string | null;
    "name": string;
  };

export type ProjectMemberCreate = {
    "role": "editor" | "viewer";
    "user_id": string;
  };

export type ProjectMemberResponse = {
    "email": string;
    "full_name": string | null;
    "role": "owner" | "editor" | "viewer";
    "user_id": string;
  };

export type ProjectResponse = {
    "created_at": string;
    "description": string | null;
    "id": string;
    "name": string;
  };

export type ProjectTaskAssigneeResponse = {
    "email": string;
    "full_name": string | null;
    "id": string;
  };

export type ProjectTaskCreate = {
    "assignee_id"?: string | null;
    "description"?: string | null;
    "due_date"?: string | null;
    "priority"?: "low" | "medium" | "high" | "urgent";
    "status"?: "backlog" | "todo" | "in_progress" | "review" | "done";
    "title": string;
  };

export type ProjectTaskMoveRequest = {
    "before_task_id"?: string | null;
    "status": "backlog" | "todo" | "in_progress" | "review" | "done";
    "task_id": string;
  };

export type ProjectTaskResponse = {
    "assignee"?: ProjectTaskAssigneeResponse | null;
    "created_at": string;
    "description": string | null;
    "due_date": string | null;
    "id": string;
    "position": number;
    "priority": "low" | "medium" | "high" | "urgent";
    "project_id": string;
    "status": "backlog" | "todo" | "in_progress" | "review" | "done";
    "title": string;
    "updated_at": string;
  };

export type ProjectTaskSummaryResponse = {
    "by_status": Record<string, number>;
    "high_priority_open": number;
    "overdue": number;
    "total": number;
    "upcoming_7_days": number;
  };

export type ProjectTaskUpdate = {
    "assignee_id"?: string | null;
    "description"?: string | null;
    "due_date"?: string | null;
    "priority"?: "low" | "medium" | "high" | "urgent" | null;
    "status"?: "backlog" | "todo" | "in_progress" | "review" | "done" | null;
    "title"?: string | null;
  };

export type ProposedAction = {
    "description"?: string | null;
    "priority"?: "low" | "medium" | "high";
    "requires_approval"?: boolean;
    "title": string;
    "type": "project.create" | "task.create" | "note.link";
  };

export type ProviderHealth = {
    "credential_status": string;
    "last_checked_at"?: string | null;
    "last_webhook_at"?: string | null;
    "linked": boolean;
    "operation_status"?: string | null;
    "provider": "telegram" | "whatsapp";
    "selected_installation_id"?: string | null;
    "webhook_stale"?: boolean;
    "webhook_status": string;
    "window_open"?: boolean | null;
  };

export type QueueCount = {
    "count": number;
    "status": "pending" | "generating" | "ready_to_send" | "sending" | "accepted" | "failed" | "uncertain" | "cancelled" | "other";
  };

export type QueueDiagnostics = {
    "counts": Array<QueueCount>;
    "failures_last_24_hours": Array<FailureCount>;
    "oldest_queued_seconds": number;
  };

export type RagAskRequest = {
    "agent_id"?: string | null;
    "document_ids"?: Array<string> | null;
    "intent"?: string | null;
    "project_id"?: string | null;
    "query": string;
    "run_id"?: string | null;
  };

export type RagAskResponse = {
    "ai_run_id"?: string | null;
    "answer": string;
    "citation_validation_failed"?: boolean;
    "citation_validation_status"?: string;
    "citations": Array<RagCitationResponse>;
    "claims"?: Array<RagClaimResponse>;
    "coverage"?: RagCoverageResponse | null;
    "degradation_reason"?: string | null;
    "evidence_revision_hash"?: string | null;
    "index_revision_ids"?: Array<string>;
    "injection_chunks_filtered"?: number;
    "latency_ms": number;
    "memory_degraded"?: boolean;
    "model_name": string;
    "no_context_found": boolean;
    "query": string;
    "retrieval_degraded"?: boolean;
    "retrieval_trace_id"?: string | null;
    "retrieved_chunk_ids": Array<string>;
  };

export type RagChunkResponse = {
    "chunk_index": number;
    "content": string;
    "document_id": string;
    "id": string;
    "metadata"?: Record<string, unknown>;
    "revision_id"?: string | null;
    "token_count": number;
  };

export type RagCitationResponse = {
    "char_end"?: number | null;
    "char_start"?: number | null;
    "chunk_id": string;
    "chunk_index"?: number | null;
    "citation_number"?: number | null;
    "document_id": string;
    "filename": string;
    "index_revision_id"?: string | null;
    "offset_coordinate_system"?: string | null;
    "offset_scope"?: string | null;
    "offset_scope_id"?: string | null;
    "page_number"?: number | null;
    "parent_context_id"?: string | null;
    "score": number;
    "section_heading"?: string | null;
    "snippet": string;
    "source_span_ids"?: Array<string> | null;
    "source_spans"?: Array<Record<string, unknown>> | null;
    "used_in_answer"?: boolean;
  };

export type RagClaimResponse = {
    "chunk_ids": Array<string>;
    "citation_numbers": Array<number>;
    "text": string;
  };

export type RagCompareRequest = {
    "baseline_mode"?: "hybrid" | "dense" | "lexical";
    "document_ids"?: Array<string> | null;
    "draft": RagRetrievalDraft;
    "intent"?: RetrievalIntent | null;
    "metadata_filter"?: RetrievalMetadataFilter | null;
    "project_id"?: string | null;
    "query": string;
    "retrieval_mode"?: "hybrid" | "dense" | "lexical";
    "top_k"?: number | null;
  };

export type RagCompareResponse = {
    "baseline": RagRetrieveResponse;
    "candidate": RagRetrieveResponse;
    "document_count": number;
    "index_revision_ids": Array<string>;
  };

export type RagCoverageResponse = {
    "coverage_ratio"?: number;
    "documents_in_scope"?: number;
    "documents_with_retrieved_evidence"?: number;
    "retrieved_passage_count"?: number;
  };

export type RagDocumentResponse = {
    "content_type": string;
    "created_at": string;
    "current_revision_id"?: string | null;
    "filename": string;
    "id": string;
    "metadata"?: Record<string, unknown>;
    "organization_id": string | null;
    "original_filename": string;
    "project_id": string | null;
    "source_type": string;
    "status": string;
    "storage_path": string | null;
    "updated_at": string;
    "user_id": string;
  };

export type RagDocumentUploadResponse = {
    "document": RagDocumentResponse;
    "ingestion_job": RagIngestionJobResponse;
  };

export type RagIngestionJobResponse = {
    "created_at": string;
    "document_id": string;
    "error_code"?: string | null;
    "error_message": string | null;
    "finished_at": string | null;
    "id": string;
    "idempotency_key"?: string | null;
    "last_heartbeat_at"?: string | null;
    "malware_scan_status"?: string;
    "max_retries"?: number;
    "parser_version"?: string | null;
    "progress_percent"?: number;
    "project_id": string | null;
    "retry_count"?: number;
    "started_at": string | null;
    "status": string;
    "user_id": string;
  };

export type RagQueryResponse = {
    "answer": string;
    "created_at": string;
    "id": string;
    "latency_ms": number;
    "model_name": string;
    "project_id": string | null;
    "query": string;
  };

export type RagRetrievalDiagnostics = {
    "branch_status"?: Record<string, string>;
    "cache": "hit" | "miss" | "bypassed";
    "dense_candidates"?: number;
    "dense_pool"?: number;
    "fused_candidates"?: number;
    "lexical_candidates"?: number;
    "lexical_pool"?: number;
    "min_cosine"?: number | null;
    "rerank_window"?: number;
    "rrf_k"?: number | null;
    "score_kind": "rrf" | "cosine" | "lexical_rank" | "none";
    "stage_timings_ms"?: Record<string, number>;
  };

export type RagRetrievalDraft = {
    "candidate_pool"?: number | null;
    "min_cosine"?: number | null;
    "reranker"?: "configured" | "none" | "heuristic";
    "rrf_k"?: number | null;
  };

export type RagRetrievedChunkResponse = {
    "char_end"?: number | null;
    "char_start"?: number | null;
    "chunk_id": string;
    "chunk_index": number;
    "content": string;
    "document_id": string;
    "filename": string;
    "index_revision_id"?: string | null;
    "offset_coordinate_system"?: string | null;
    "offset_scope"?: string | null;
    "offset_scope_id"?: string | null;
    "page_number"?: number | null;
    "rank"?: number | null;
    "retrieval_sources"?: Array<string>;
    "score": number;
    "source_span_ids"?: Array<string> | null;
    "source_spans"?: Array<Record<string, unknown>> | null;
    "used_in_answer"?: boolean;
  };

export type RagRetrieveRequest = {
    "document_ids"?: Array<string> | null;
    "intent"?: RetrievalIntent | null;
    "metadata_filter"?: RetrievalMetadataFilter | null;
    "project_id"?: string | null;
    "query": string;
    "retrieval_mode"?: "hybrid" | "dense" | "lexical";
    "top_k"?: number | null;
  };

export type RagRetrieveResponse = {
    "chunks": Array<RagRetrievedChunkResponse>;
    "coverage"?: RagCoverageResponse | null;
    "degradation_reason"?: string | null;
    "degraded"?: boolean;
    "diagnostics"?: RagRetrievalDiagnostics | null;
    "fusion_method"?: string | null;
    "index_revision_ids"?: Array<string>;
    "injection_chunks_filtered"?: number;
    "intent"?: string | null;
    "no_matches"?: boolean;
    "reranker"?: string | null;
    "reranking_status"?: "skipped" | "applied" | "fallback" | null;
    "retrieval_trace_id"?: string | null;
  };

export type RagSourcePreviewResponse = {
    "chunk_id": string;
    "content": string;
    "document_id": string;
    "original_pdf_url"?: string | null;
    "page_number"?: number | null;
    "revision_id": string | null;
    "section_heading"?: string | null;
    "sheet_id"?: string | null;
    "source_spans"?: Array<Record<string, unknown>> | null;
    "table_row_end"?: number | null;
    "table_row_start"?: number | null;
  };

export type ReadToolPolicy = {
    "data_class"?: string;
    "effect"?: string;
    "enabled"?: boolean;
    "owner_scope"?: string;
    "required_scopes"?: Array<string>;
    "timeout_seconds"?: number | null;
  };

export type RecordingAudioResponse = {
    "expires_in": number;
    "recording_id": string;
    "url": string;
  };

export type RecordingCreate = {
    "conversation_id"?: string | null;
    "metadata"?: Record<string, unknown>;
    "mode"?: "dictation" | "chat" | "note" | "meeting";
    "project_id"?: string | null;
    "retention"?: "standard" | "private" | "temporary";
    "source"?: string;
    "title"?: string | null;
  };

export type RecordingDetail = {
    "assets"?: Array<AudioAssetResponse>;
    "conversation_id"?: string | null;
    "created_at": string;
    "duration_ms"?: number | null;
    "error_code"?: string | null;
    "id": string;
    "language"?: string | null;
    "mode": string;
    "organization_id"?: string | null;
    "project_id"?: string | null;
    "retention": string;
    "source": string;
    "status": string;
    "title"?: string | null;
    "transcripts"?: Array<TranscriptResponse>;
    "updated_at": string;
  };

export type RecordingListResponse = {
    "items": Array<RecordingResponse>;
    "total": number;
  };

export type RecordingResponse = {
    "conversation_id"?: string | null;
    "created_at": string;
    "duration_ms"?: number | null;
    "error_code"?: string | null;
    "id": string;
    "language"?: string | null;
    "mode": string;
    "organization_id"?: string | null;
    "project_id"?: string | null;
    "retention": string;
    "source": string;
    "status": string;
    "title"?: string | null;
    "updated_at": string;
  };

export type RelatedNoteResponse = {
    "category": string;
    "note_id": string;
    "score": number;
    "shared_tags"?: Array<string>;
    "title": string;
  };

export type ResendRequest = {
    "acknowledge_duplicate": boolean;
    "binding_id": string;
    "request_id": string;
  };

export type ResendVerificationRequest = {
    "email": string;
  };

export type ResetPasswordRequest = {
    "new_password": string;
    "token": string;
  };

export type RetrievalIntent = "fact" | "definition" | "evidence" | "comparison" | "synthesis" | "contradiction" | "semantic_search";

export type RetrievalMetadataFilter = {
    "formats"?: Array<"text" | "markdown" | "pdf" | "docx" | "csv" | "xlsx"> | null;
    "languages"?: Array<string> | null;
    "page_from"?: number | null;
    "page_to"?: number | null;
  };

export type SegmentResponse = {
    "confidence"?: number | null;
    "end_ms": number;
    "id": string;
    "language"?: string | null;
    "sequence": number;
    "speaker_id"?: string | null;
    "start_ms": number;
    "text": string;
    "words_json"?: Array<unknown>;
  };

export type SegmentUploadResponse = {
    "asset_id": string;
    "recording_id": string;
    "sequence": number;
    "size_bytes": number;
    "track_id": string;
  };

export type SendRequest = {
    "binding_id": string;
    "provider": "telegram" | "whatsapp";
    "request_id": string;
    "text": string;
  };

export type ServerConfigurationView = {
    "auth"?: "bearer" | "none";
    "capabilities"?: Array<string>;
    "description"?: string;
    "display_name"?: string | null;
    "enabled"?: boolean;
    "endpoint": string;
    "name": string;
    "read_only_tools"?: Array<string>;
    "read_tool_policies"?: Record<string, ReadToolPolicy>;
    "revision": string | null;
    "setup_url"?: string | null;
    "source": "environment" | "database";
    "status"?: "available" | "disabled" | "invalid";
    "transport"?: string;
  };

export type ServerConfigurationWrite = {
    "auth"?: "bearer" | "none";
    "capabilities"?: Array<string>;
    "description"?: string;
    "display_name"?: string | null;
    "enabled"?: boolean;
    "endpoint": string;
    "expected_revision"?: string | null;
    "read_only_tools"?: Array<string>;
    "read_tool_policies"?: Record<string, ReadToolPolicy>;
    "setup_url"?: string | null;
    "transport"?: string;
  };

export type ServerDiscoveryRequest = {
    "auth"?: "none" | "bearer";
    "bearer_token"?: string | null;
    "endpoint": string;
  };

export type ServerRevisionRequest = {
    "expected_revision": string | null;
  };

export type ServerView = {
    "auth": string;
    "capabilities"?: Array<string>;
    "description"?: string;
    "display_name"?: string | null;
    "host": string;
    "name": string;
    "setup_url"?: string | null;
  };

export type SessionResponse = {
    "created_at": string;
    "expires_at": string;
    "id": string;
  };

export type SignInRequest = {
    "email": string;
    "mfa_code"?: string | null;
    "password": string;
  };

export type SignUpRequest = {
    "admin_invite_code"?: string | null;
    "email": string;
    "full_name"?: string | null;
    "password": string;
  };

export type SpeechMetadataResponse = {
    "enabled": boolean;
    "max_audio_bytes": number;
    "max_duration_seconds": number;
  };

export type SubscriptionPlanCreate = {
    "code": string;
    "description"?: string | null;
    "features"?: Array<string>;
    "interval": string;
    "is_default"?: boolean;
    "name": string;
    "price_cents": number;
  };

export type SubscriptionPlanResponse = {
    "code": string;
    "created_at": string;
    "description": string | null;
    "features": Array<string>;
    "id": string;
    "interval": string;
    "is_active": boolean;
    "is_default": boolean;
    "name": string;
    "price_cents": number;
    "updated_at": string;
  };

export type SubscriptionPlanUpdate = {
    "description"?: string | null;
    "features"?: Array<string> | null;
    "interval"?: string | null;
    "is_active"?: boolean | null;
    "is_default"?: boolean | null;
    "name"?: string | null;
    "price_cents"?: number | null;
  };

export type SubscriptionSelectionRequest = {
    "plan_code": string;
  };

export type ToolConsent = {
    "tool_ids": Array<string>;
    "version": number;
  };

export type ToolView = {
    "approved": boolean;
    "description": string;
    "eligible_reason"?: string | null;
    "executable"?: boolean;
    "fingerprint": string;
    "id": string;
    "input_schema": Record<string, unknown>;
    "name": string;
    "output_schema"?: Record<string, unknown> | null;
    "policy"?: ReadToolPolicy;
    "version"?: number;
  };

export type TranscriptionResponse = {
    "duration_ms"?: number | null;
    "language"?: string | null;
    "language_probability"?: number | null;
    "model": string;
    "processing_ms"?: number | null;
    "provider": string;
    "recording_id"?: string | null;
    "revision"?: number | null;
    "segments"?: Array<TranscriptionSegment>;
    "status"?: "partial" | "final";
    "text": string;
    "transcript_id"?: string | null;
  };

export type TranscriptionSegment = {
    "avg_logprob"?: number | null;
    "end_ms": number;
    "id"?: string | null;
    "language"?: string | null;
    "no_speech_probability"?: number | null;
    "speaker_id"?: string | null;
    "start_ms": number;
    "text": string;
    "words"?: Array<TranscriptionWord>;
  };

export type TranscriptionWord = {
    "end_ms": number;
    "probability"?: number | null;
    "start_ms": number;
    "text": string;
  };

export type TranscriptPatch = {
    "language"?: string | null;
    "segments"?: Array<TranscriptSegmentEdit> | null;
    "text"?: string | null;
  };

export type TranscriptResponse = {
    "created_at": string;
    "created_by_user_id"?: string | null;
    "id": string;
    "kind": string;
    "language"?: string | null;
    "model"?: string | null;
    "parent_transcript_id"?: string | null;
    "processing_ms"?: number | null;
    "provider"?: string | null;
    "recording_id": string;
    "revision": number;
    "segments"?: Array<SegmentResponse>;
    "status": string;
    "text": string;
    "version": number;
  };

export type TranscriptSegmentEdit = {
    "confidence"?: number | null;
    "end_ms": number;
    "id"?: string | null;
    "language"?: string | null;
    "speaker_id"?: string | null;
    "start_ms": number;
    "text": string;
    "words"?: Array<Record<string, unknown>>;
  };

export type UserDirectoryResponse = {
    "email": string;
    "full_name": string | null;
    "id": string;
  };

export type UserProfileResponse = {
    "email": string;
    "full_name": string | null;
    "id": string;
    "is_verified": boolean;
    "mfa_enabled": boolean;
  };

export type UserProfileUpdate = {
    "full_name"?: string | null;
  };

export type UserSubscriptionResponse = {
    "cancel_at_period_end": boolean;
    "created_at": string;
    "current_period_end": string | null;
    "id": string;
    "plan": SubscriptionPlanResponse;
    "started_at": string;
    "status": string;
    "updated_at": string;
  };

export type ValidationError = {
    "ctx"?: Record<string, unknown>;
    "input"?: unknown;
    "loc": Array<string | number>;
    "msg": string;
    "type": string;
  };

export type VerifyEmailRequest = {
    "token": string;
  };

export type WebhookEndpointCreate = {
    "description"?: string | null;
    "events"?: Array<string>;
    "target_url": string;
  };

export type WebhookEndpointCreateResponse = {
    "created_at": string;
    "description": string | null;
    "events": Array<string>;
    "id": string;
    "is_active": boolean;
    "last_response_status": number | null;
    "last_tested_at": string | null;
    "signing_secret": string;
    "target_url": string;
    "updated_at": string;
  };

export type WebhookEndpointResponse = {
    "created_at": string;
    "description": string | null;
    "events": Array<string>;
    "id": string;
    "is_active": boolean;
    "last_response_status": number | null;
    "last_tested_at": string | null;
    "target_url": string;
    "updated_at": string;
  };

export type WebhookEndpointUpdate = {
    "description"?: string | null;
    "events"?: Array<string> | null;
    "is_active"?: boolean | null;
    "target_url"?: string | null;
  };

export type WebhookTestResponse = {
    "delivered": boolean;
    "error"?: string | null;
    "response_preview"?: string | null;
    "status_code"?: number | null;
  };

export type WebhookView = {
    "callback_url": string | null;
    "error_code"?: string | null;
    "generation"?: number | null;
    "last_event_at": string | null;
    "observed_generation"?: number | null;
    "operation_error"?: string | null;
    "operation_status"?: string | null;
    "status": string;
  };
