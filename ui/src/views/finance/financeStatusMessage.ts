export function financeStatusMessage(code: string): string {
  if (code === 'storage_owner_mismatch')
    return "These Finance files belong to another project. Restore this project's matching files from a verified backup, then refresh. No existing records were replaced."
  if (code === 'atomic_publication_unavailable')
    return 'Project Finance data could not be safely initialized. Repair the local StackOS installation, then refresh. Existing files are preserved.'
  if (
    [
      'migration_required',
      'legacy_access_corrupt',
      'legacy_history_requires_recovery',
      'legacy_project_identity_ambiguous',
      'legacy_root_changed',
      'legacy_root_overlap',
      'legacy_root_shared',
      'legacy_mapping_changed',
      'legacy_source_changed',
      'migration_too_large',
    ].includes(code)
  )
    return 'Existing Finance data needs a one-time migration or repair before this project can open it. Ask an agent to inspect the existing source records and project ownership, then refresh. No existing records were replaced.'
  if (['not_configured', 'storage_missing', 'storage_metadata_missing'].includes(code))
    return 'Project Finance data is missing. Restore a verified backup if records already exist, then refresh. No existing records were replaced.'
  if (
    [
      'corrupt_workspace',
      'storage_metadata_corrupt',
      'publication_metadata_corrupt',
      'storage_custody_requires_repair',
      'storage_requires_repair',
      'storage_not_ready',
      'unreadable_or_invalid_workspace',
    ].includes(code)
  )
    return 'Project Finance data needs repair. Preserve the existing files and repair the records or restore a verified backup, then refresh. No existing records were replaced.'
  if (
    [
      'root_changed',
      'storage_identity_mismatch',
      'unsafe_storage_metadata',
      'unsafe_storage_alias',
      'unsafe_storage_lock',
      'unsafe_or_changing_storage',
      'storage_lock_changed',
      'storage_changed',
      'storage_publication_incomplete',
      'storage_publication_conflict',
      'storage_outcome_unknown',
    ].includes(code)
  )
    return 'Project Finance storage could not be safely verified. Check the existing records and project ownership, or restore a verified backup, then refresh. No existing records were replaced.'
  const messages: Record<string, string> = {
    unreadable: 'Project Finance data cannot be read. Check local file permissions, then refresh.',
    unsupported_version:
      'Project Finance data uses an unsupported version. Use a compatible StackOS version and preserve the existing files.',
    denied: 'Project Finance data access was denied. Check local permissions, then refresh.',
    access_denied: 'Project Finance data access was denied. Check local permissions, then refresh.',
    invalid_root:
      'Project Finance storage could not be safely read. Check local permissions and preserve the existing files, then refresh.',
    writer_busy:
      'Project Finance data is busy. Wait for the current write or backup to finish, then refresh.',
  }
  return Object.prototype.hasOwnProperty.call(messages, code)
    ? messages[code]!
    : 'Project Finance data is unavailable. Refresh or check the local storage.'
}
