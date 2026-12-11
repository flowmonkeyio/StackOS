import type { components } from '@/api'
import { callOperation } from '@/lib/operations'

type ApiBackupOutcome = components['schemas']['BackupOutcomeOut']
type ApiBackupStatus = components['schemas']['BackupStatusOut']
type ApiBackupConfigureInput = components['schemas']['BackupConfigureInput']
type ApiBackupStatusEnvelope = components['schemas']['WriteEnvelope_BackupStatusOut_']
type ApiBackupCreateEnvelope = components['schemas']['WriteEnvelope_BackupCreateOut_']

export type BackupTarget = components['schemas']['BackupTargetOut']
export type BackupError = components['schemas']['BackupErrorOut']
export type BackupOutcome = Partial<ApiBackupOutcome>
export type BackupStatus = Omit<ApiBackupStatus, 'last_attempt' | 'last_success'> & {
  last_attempt: BackupOutcome | null
  last_success: BackupOutcome | null
}
export type BackupPatch = {
  [K in 'enabled' | 'interval_hours' | 'keep_last' | 'recipient_public_key']?: NonNullable<
    ApiBackupConfigureInput[K]
  >
}

export function loadBackupStatus(): Promise<BackupStatus> {
  return callOperation<BackupStatus>('backup.status', {})
}

export async function configureBackups(patch: BackupPatch): Promise<BackupStatus> {
  const value = await callOperation<ApiBackupStatusEnvelope>('backup.configure', { ...patch })
  return value.data
}

export async function createBackup(): Promise<void> {
  await callOperation<ApiBackupCreateEnvelope>('backup.create', {})
}
