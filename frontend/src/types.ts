// Shared types mirroring the FastAPI backend's JSON contract exactly
// (omni_sync/web/routers/*.py + omni_sync/accounts/*.py). Keep this
// file in sync with the backend if the contract ever changes shape.

export type AuthKind = 'oauth_redirect' | 'oauth_device' | 'token_paste' | 'api_key' | 'public_link'

export type AccountState = 'connected' | 'expired' | 'unconfigured' | 'error'

export interface AccountField {
  key: string
  label: string
  secret: boolean
  help: string
  required: boolean
  /** Current stored value, pre-filled on reconnect — empty for secrets (never echoed). */
  value?: string
  /** Whether a value is already stored (so a secret can show "leave blank to keep"). */
  configured?: boolean
}

export interface AccountCapabilities {
  /** The credentials can list and open the signed-in account's playlists. */
  library_read: boolean
  /** The credentials can create and edit playlists in the signed-in account. */
  library_write: boolean
  /** The credentials can open a public playlist URL as a transfer source. */
  public_playlist_read: boolean
  /** The credentials can add to and remove from the provider's own liked /
   * loved collection. Separate from `library_write` because a service can have
   * one without the other: Last.fm can love a track but has no playlists. */
  favorites_write?: boolean
}

export interface Account {
  /** Stable selectable profile id. Never equal to a provider type id. */
  id: string
  /** Connector/catalog type shared by one or more profiles. */
  provider: string
  provider_name: string
  label: string
  is_default: boolean
  removable: boolean
  /** Whether the profile has a tile on Accounts. Older snapshots omit this. */
  show_in_accounts?: boolean
  name: string
  auth_kind: AuthKind
  fields: AccountField[]
  playlist_browser?: { login_url: string; request_hint: string; active: boolean }
  state: AccountState
  detail: string | null
  /** Whether this service can be a sync/transfer peer (reads and writes tracks).
   * False for history services like Last.fm, which have no playlists to write.
   * The transfer pickers filter on this, then on the account's capabilities. */
  transferable: boolean
  /** Whether the provider has playlists at all. False for Last.fm, which still
   * contributes read-only collections as a sync source and can receive loves,
   * so the sync wizard offers it while never offering it a playlist. */
  supports_playlists?: boolean
  /** Whether the provider implements its own liked/favorite collection. */
  supports_favorites?: boolean
  /** Whether the provider can supply tracks to a sync. True for every peer and
   * for Last.fm, which is input-only but readable. */
  source_capable?: boolean
  /** Where the provider must redirect back to, for `oauth_redirect` connectors.
   * Last.fm asks for this while its API application is being registered, which
   * is before any token exists, so the wizard shows it up front. Absent when
   * the connector needs no callback or the public URL is misconfigured. */
  callback_url?: string | null
  /** A Last.fm API approval has started but its callback has not succeeded. */
  authorization_pending?: boolean
  /** A browser session is selected, even if it needs to be renewed. */
  browser_mode?: boolean
  browser_renewable?: boolean
  browser_session_updated_at?: number | null
  browser_verification_warning?: string
  /** Whether this service can replay date-added order into an existing playlist.
   * False where the provider's writes can't express the repair safely (Deezer),
   * which greys out the transfer form's "preserve order" switch. */
  preserves_order: boolean
  /** Whether a new playlist can be created public on this account. False where
   * the account's API always creates private playlists (Apple Music, Spotify
   * cookie write mode, Deezer without a web session). Optional for account
   * data cached by older releases, which read as private-only. */
  public_playlists?: boolean
  /** Fields of an existing playlist this account can edit in SongMirror.
   * Empty where the service has no verified update call; absent in account
   * data cached by older releases. */
  editable_details?: PlaylistDetailField[]
  /** Operations granted by the current credentials. Optional only so a cached
   * account payload from an older SongMirror release can be upgraded safely. */
  capabilities?: AccountCapabilities
}

/** Shared shape for the plain `{ok: true}` acks (config save, settings save,
 * disconnect). */
export interface OkResponse {
  ok: true
}

export interface ConnectRedirectResponse {
  kind: 'redirect'
  url: string
  redirect_uri: string
}

export interface ConnectDeviceResponse {
  kind: 'device'
  user_code: string
  verification_url: string
  device_code: string
  interval: number
}

/** Direct connect responses submit values immediately and get a
 * status back instead of a redirect/device hand-off. */
export interface ConnectDirectResponse {
  kind: 'token_paste' | 'api_key' | 'public_link'
  state: AccountState
  detail: string | null
  capabilities?: AccountCapabilities
}

export type ConnectResponse = ConnectRedirectResponse | ConnectDeviceResponse | ConnectDirectResponse

export interface PollResponse {
  state: AccountState
  detail: string | null
  capabilities?: AccountCapabilities
}

/** Public settings projection; PUT accepts only supported editable fields.
 * Credentials are never round-tripped to the browser. */
export type Settings = Record<string, string>

export interface TargetSummary {
  name: string
  /** A one-way destination returned an incomplete playlist directory. Writes
   * were skipped for data safety; reconnecting credentials is not the remedy. */
  directory_incomplete?: boolean
  /** A one-way destination whose credentials failed is reported here without
   * discarding successful sibling destinations or failing the whole pass. */
  auth_error?: boolean
  error?: string | null
  added: number
  removed: number
  missing: number
  held: number
  /** Holds caused specifically by an unresolved source/destination catalog
   * match. Unlike `held`, this excludes removals blocked for other reasons. */
  uncertain_matches?: number
  deferred: number
  /** Existing newer tracks replayed to keep relative provider-added chronology. */
  chronology_replayed?: number
  /** Removals held back this pass because they exceeded max_removals and the sync
   * hasn't opted into draining them — surfaced so the skip isn't silent. */
  removals_skipped: number
  created: number
  skipped: number
  /** Playlists this pass could not sync. The pass carries on past each one, so
   * `ok` stays true and this count is the only thing separating it from a clean
   * pass. Absent on passes recorded before this was reported. */
  failed?: number
  /** Tracks whose ISRC had to be looked up one call at a time, because no
   * extended-quota app could serve the batch endpoint. Non-zero means the pass
   * ran on the slow, daily-capped path. */
  isrc_fallback?: number
  /** Stable provider entries whose canonical metadata changed in place. These
   * are repairs, not playlist removals or additions. */
  identity_changes?: number
  /** Source identities absent from one trusted snapshot and awaiting another. */
  unconfirmed_absences?: number
  /** Source identities absent from two consecutive trusted snapshots. */
  confirmed_absences?: number
  /** Provider reads ignored because their shape was incomplete or ambiguous. */
  read_anomalies?: number
  /** Which tracks the cap kept, and why. Bounded by the backend, so it can be
   * shorter than `removals_skipped` — that count remains the total. Absent on
   * passes recorded before this was reported. */
  held_removals?: HeldRemoval[]
  change_diagnostics?: ChangeDiagnostic[]
  /** Which playlists failed and why. Bounded by the backend, so it can be shorter
   * than `failed` — that count remains the total. */
  failures?: PassFailure[]
}

/** One playlist a pass gave up on, with the error that stopped it. */
export interface PassFailure {
  playlist: string
  error: string
}

/** One track a removal cap kept, named with the playlist and service it would
 * have been deleted from. */
export interface HeldRemoval {
  target: string
  playlist: string
  track: string
  artist: string
  reason: string
  category?: ChangeDiagnosticCategory
  source?: string
  evidence?: string
}

export type ChangeDiagnosticCategory =
  | 'identity_migration'
  | 'authority_baseline'
  | 'playlist_recreated'
  | 'unconfirmed_absence'
  | 'confirmed_absence'
  | 'incomplete_read'
  | 'mirror_read_failed'
  | 'ambiguous_identity'
  | 'replacement_blocked'
  | 'confirmed_removal_disabled'
  | 'removal_cap'
  | 'uncertain_match'
  | 'unavailable_on_provider'

export interface ChangeDiagnostic {
  category: ChangeDiagnosticCategory
  playlist: string
  provider: string
  count: number
  evidence: string
}

export interface PassSummary {
  mode: string
  execute: boolean
  started_at?: number
  /** A failed/preview pass may never record a duration. */
  duration_s: number | null
  ok: boolean
  error: string | null
  per_target: TargetSummary[]
  storage_error?: 'container' | 'local'
  /** Merge-only constituent read/dedupe/deletion-guard accounting. */
  aggregate?: AggregatePassSummary
}

export interface AggregatePassSummary {
  sources: number
  sources_read: number
  sources_failed: number
  input_tracks: number
  union_tracks: number
  duplicates: number
  removal_strategy: MergeRemovalStrategy
  removals_guarded: boolean
  destination_provider: string
  destination_playlist_id: string
}

/** One entry of GET /api/sync/status's `jobs` array — this job's own
 * schedule/run state, alongside its most recent pass. */
export interface SyncJobStatus {
  id: string
  name: string
  enabled: boolean
  running: boolean
  /** Triggered but waiting behind the currently-running pass (passes are
   * serialized). Drives the "Queued" badge. */
  queued: boolean
  /** Its last pass was cut short by Pause and can be resumed (re-run). */
  paused: boolean
  /** While running, a pause/stop requested but not yet in effect (it halts at the
   * next checkpoint) — drives the "Pausing…" / "Stopping…" label. */
  pending: 'pause' | 'stop' | null
  next_run_at: number | null
  last: PassSummary | null
  sync_mode?: SyncMode
  source_count?: number
  destination?: SyncDestination | null
  removal_strategy?: MergeRemovalStrategy
}

export interface SyncStatus {
  /** Any job currently running — a scheduled pass or a manual run. */
  running: boolean
  /** While a pass runs: "preview" (dry run — checks everything, changes
   * nothing) or "execute" (a real sync); null when idle. */
  mode: 'preview' | 'execute' | null
  /** id of the job currently running, or null when idle — look it up in
   * `jobs` for its name. */
  running_job: string | null
  /** The global auto-sync master switch (POST /api/sync/schedule). */
  master: boolean
  /** `master` AND at least one job is enabled — the dashboard's "auto-sync
   * is active" signal. */
  scheduled: boolean
  /** Epoch seconds of the soonest scheduled run across all enabled jobs, or
   * `null` when nothing is scheduled. */
  next_run_at: number | null
  /** The most recent pass from any job. */
  last: PassSummary | null
  jobs: SyncJobStatus[]
}

export type SyncMode = 'oneway' | 'group' | 'nway' | 'merge'

export type SyncSourceKind = 'library' | 'public'
export type MergeRemovalStrategy = 'append_only' | 'mirror'

/** One ordered merge constituent. Public links are resolved once to the same
 * provider/id shape used by library rows, so scheduled runs never depend on a
 * source being followed or saved. */
export interface SyncSource {
  /** Stable account profile id (legacy payloads may contain a provider id). */
  provider: string
  playlist_id: string
  name: string
  kind: SyncSourceKind
  external_url: string
}

/** A blank playlist_id creates `name` on the first execute pass. */
export interface SyncDestination {
  /** Stable account profile id (legacy payloads may contain a provider id). */
  provider: string
  playlist_id: string
  name: string
}

export type LikedTrackRoute =
  | { kind: 'native' }
  | { kind: 'playlist'; name: string }

export type LikedTrackRoutes = Record<string, LikedTrackRoute>

/** GET/POST/PUT /api/syncs — one independent, named sync configuration
 * (multiple jobs can run side by side, Soundiiz-style). `providers` and
 * `playlists` are comma-separated strings — the same convention as the
 * legacy /api/settings PROVIDERS/PLAYLISTS keys, not arrays. The download
 * folder/format themselves are global (`/api/settings` DOWNLOAD_DIR /
 * LOCAL_MIRROR_FORMAT, see Settings) — a job only opts in via `download`. */
export interface SyncJob {
  id: string
  name: string
  enabled: boolean
  mode: SyncMode
  /** One-way source, or the provider whose playlist names/order lead an
   * authoritative group. Ignored for fully N-way jobs. */
  source: string
  /** Comma-separated membership authorities in group mode. Mirrors never
   * contribute playlist changes back into this set. */
  authorities: string
  providers: string
  playlists: string
  /** Whether ordinary playlists participate; false represents a liked-only job. */
  sync_playlists: boolean
  /** Include one provider's built-in liked/favorite track collection. */
  liked_tracks: boolean
  /** One-way additive native saved-album collection, separate from tracks. */
  saved_albums?: boolean
  /** Destination provider -> built-in liked collection or a named playlist. */
  liked_routes: LikedTrackRoutes
  interval: string
  max_adds: number
  max_removals: number
  /** When true, removals over max_removals drain in capped batches across passes
   * instead of being held back. Default false (held back for safety). */
  apply_large_removals: boolean
  /** When true, unmatched uploads/edits/covers fall back to the plain original
   * song by the same artist on mirrors/destinations. Default false. */
  match_originals?: boolean
  download: boolean
  /** Ordered constituent sources and one destination for merge mode. Empty/null
   * on legacy one-way, authority-group, and N-way jobs. */
  sources: SyncSource[]
  destination: SyncDestination | null
  removal_strategy: MergeRemovalStrategy
}

/** POST /api/syncs (create) / PUT /api/syncs/{id} (merge-update) body —
 * every field optional. Create fills in SyncJob's own server-side defaults
 * for anything omitted; update leaves omitted fields untouched rather than
 * resetting them. */
export type SyncJobUpsertRequest = Partial<SyncJob>

export interface RunResponse {
  queued: true
}

export interface ScheduleRequest {
  interval?: string
  action?: 'pause' | 'resume'
}

/** One line of the live SSE feed. `data` carries kind-specific extras (e.g.
 * `{dry: boolean}` for add/remove, `{detail: string}` for section) that the
 * UI doesn't need to render today but may display opportunistically. */
export type EventKind = 'add' | 'remove' | 'hold' | 'repair' | 'miss' | 'download' | 'note' | 'warn' | 'summary' | 'section'

export interface SyncRun {
  id: number
  job: string
  execute: boolean
  started_at: number
  status: 'finished' | 'issues' | 'failed' | 'paused' | 'stopped'
}

export interface HistoryPage {
  older: number | null
  newer: number | null
}

export interface SyncRunPage extends HistoryPage {
  runs: SyncRun[]
  current: ActiveSyncRun | null
}

export interface ActiveSyncRun {
  job: string
  execute: boolean
  started_at: number
  events: SyncEvent[]
}

export interface SyncRunLog extends SyncRun, HistoryPage {
  events: SyncEvent[]
  truncated: boolean
}

export interface AuditEntry {
  id: number
  ts: number
  resource: 'settings' | 'account' | 'sync' | 'playlist' | 'tracks' | 'link' | 'transfer' | 'backup'
  action: 'added' | 'updated' | 'removed' | 'queued' | 'disconnected'
}

export interface AuditPage extends HistoryPage {
  entries: AuditEntry[]
}

export interface SyncEvent {
  ts: number
  kind: EventKind
  tag: string
  message: string
  data?: Record<string, unknown> | null
}

/** GET /api/playlists?provider=<id> — one entry per playlist on that service.
 * `image` is a cover-art URL and may be an empty string (no art available).
 * `count` is `null` when the service doesn't expose a track count cheaply
 * (Apple Music) — never render the literal "null", see formatTrackCount(). */
/** An existing playlist field SongMirror can change on some services. */
export type PlaylistDetailField = 'name' | 'description' | 'public'

/** PATCH /api/playlists/{account}/{playlist} body: only the changed fields. */
export type PlaylistDetailsUpdate = Partial<{ name: string; description: string; public: boolean }>

export interface ProviderPlaylist {
  id: string
  name: string
  /** Plain-text description when the provider's library listing carries one. */
  description?: string
  /** Visibility as the library listing reports it; null when it doesn't. */
  public?: boolean | null
  count: number | null
  image: string
  /** First-party web-player URL for opening this exact playlist. */
  external_url: string
  /** False for a followed (non-owned) playlist. Drives Created/Followed grouping. */
  owned?: boolean
  /** Browser-connected YouTube libraries distinguish Music from video-only lists. */
  library_kind?: 'music' | 'video'
}

export interface ProviderPlaylistTrack {
  /** Zero-based position from the provider read; used as an optimistic edit guard. */
  position: number
  id: string
  isrc: string
  occurrence_id: string
  name: string
  artist: string
  album: string | null
  duration_ms: number | null
  image: string
  added_at: string
  external_url: string
  /** TIDAL relationship retained after its catalog metadata disappeared. */
  unavailable?: boolean
}

export interface ProviderPlaylistDetail extends ProviderPlaylist {
  provider: string
  description: string
  editable: boolean
  tracks: ProviderPlaylistTrack[]
  /** Opaque provider cursor while a large playlist is loading progressively. */
  next_cursor?: string | null
  complete?: boolean
}

/** Lossless SongMirror backups use json/xml. The playlist-scoped Soundiiz
 * option follows Soundiiz's documented importable JSON array shape. */
export type PlaylistExportFormat = 'json' | 'xml' | 'soundiiz'

export type PlaylistBackupFormat = 'json' | 'xml'

export interface PlaylistBackupSuccess {
  at: string
  filename: string
  format: PlaylistBackupFormat
  playlist_count: number
  track_count: number
  pruned: number
}

/** Where a backup run is: waiting for a sync or transfer to release the
 * shared engine, reading playlists, or saving the snapshot file. The counts
 * appear once the playlist list has been read. */
export interface PlaylistBackupProgress {
  phase: 'waiting' | 'reading' | 'saving'
  /** Playlists fully read so far. */
  done?: number
  total?: number
  /** Tracks read so far. */
  tracks?: number
  /** The playlist being read now; null after the last one. */
  playlist?: string | null
}

export interface PlaylistBackupFailure {
  at: string
  /** User-facing summary. */
  error: string
  /** The provider-level cause behind the summary, with URL query strings
   * removed. Absent when the summary is already the cause. */
  detail?: string
  /** Where the run stopped. */
  progress?: PlaylistBackupProgress
}

/** One managed snapshot file in the schedule's current backup folder. */
export interface PlaylistBackupSnapshot {
  filename: string
  format: PlaylistBackupFormat
  /** Bytes on disk. */
  size: number
  /** UTC ISO timestamp taken from the file name. */
  created_at: string
}

/** GET /api/playlist-backups — one persistent account-wide backup schedule
 * plus its provider metadata, scheduler state, and durable run history. */
export interface PlaylistBackupJob {
  /** Stable account profile id used by the schedule, storage, and API routes. */
  account_id: string
  /** Connector/catalog type shared by one or more accounts. */
  provider: string
  /** Provider brand name, such as Spotify. */
  provider_name: string
  /** Profile-aware display name, such as Spotify · Alex. */
  account_name: string
  enabled: boolean
  interval: string
  format: PlaylistBackupFormat
  /** Maximum snapshots retained; zero keeps every snapshot. */
  retention: number
  running: boolean
  /** Live phase and counts while running; null before a queued run starts
   * and whenever nothing is running. */
  progress: PlaylistBackupProgress | null
  next_run_at: number | null
  snapshot_count: number
  storage_path: string
  storage_error?: string | null
  storage_dir: string
  default_storage_dir: string
  last_success: PlaylistBackupSuccess | null
  last_failure: PlaylistBackupFailure | null
}

export interface PlaylistBackupUpdate {
  enabled?: boolean
  interval?: string
  format?: PlaylistBackupFormat
  retention?: number
  storage_dir?: string
}

export interface FolderPickerConfig {
  scope?: 'container' | 'computer'
  locations: Array<{ name: string; path: string }>
  mounts: Array<{ host: string; server: string }>
}

export interface FolderListing {
  path: string
  parent: string | null
  breadcrumbs: Array<{ name: string; path: string }>
  directories: Array<{ name: string; path: string }>
  writable: boolean
}

export interface QueueResponse {
  queued: boolean
}

export interface RemovePlaylistTrackRequest {
  position: number
  track_id: string
  occurrence_id?: string
}

export interface RemovePlaylistTracksRequest {
  tracks: RemovePlaylistTrackRequest[]
}

export type LinkDirection = 'oneway' | 'nway'

/** Provider id -> playlist id, or `null` to create a new same-named playlist
 * on that service. A provider absent from this map isn't part of the link. */
export type LinkMembers = Record<string, string | null>

/** GET /api/links entry — an explicit cross-service playlist pairing (for
 * playlists that don't share a name, or to scope a sync to specific
 * services). */
export interface PlaylistLink {
  id: string
  name: string
  members: LinkMembers
  direction: LinkDirection
  source: string | null
  enabled: boolean
}

/** PUT /api/links body — omit `id` to create a new link; include it to
 * update an existing one. */
export interface LinkUpsertRequest {
  id?: string
  name: string
  members: LinkMembers
  direction: LinkDirection
  source: string | null
  enabled: boolean
}

export type TransferStatus = 'queued' | 'running' | 'done' | 'error' | 'busy' | 'paused' | 'stopped'

export interface TransferEndpoint {
  account: string
  provider: string
  name?: string
  /** Null for a "Create new" destination until the transfer creates it. */
  playlist_id: string | null
  playlist_name: string
}

/** A destination track that couldn't be automatically matched during a
 * transfer, awaiting a manually pasted match. */
export interface TransferConflict {
  key: string
  name: string
  artist: string
  resolved: boolean
  /** Saved destination choice, pending application until applied is true. */
  dest_id?: string
  applied?: boolean
}

/** GET /api/transfers/{id} — a one-off "copy playlist A -> B" job. */
export interface TransferJob {
  id: string
  status: TransferStatus
  source: TransferEndpoint
  dest: TransferEndpoint
  added: number
  deferred: number
  /** Whether this copy was asked to repair the destination's date-added order. */
  preserve_order?: boolean
  /** Existing newer tracks replayed after a recovered earlier conflict. */
  chronology_replayed?: number
  /** Hidden source relationships skipped because the provider exposes no metadata. */
  unavailable?: number
  /** Tracks to examine in the current metadata or matching phase, or 0
   * before the source playlist has been read. */
  total: number
  /** Tracks examined in the current phase (0..total). */
  processed: number
  /** Writing progress is separate from reading and matching the source. */
  phase?: 'waiting' | 'reading' | 'metadata' | 'matching' | 'copying'
  written?: number
  write_total?: number
  conflicts: TransferConflict[]
  error: string | null
  created_at?: string
  started_at?: string | null
  finished_at?: string | null
  updated_at?: string
  historical?: boolean
}

export interface TransferAuditEvent {
  at: string
  kind: string
  status: TransferStatus
  phase?: TransferJob['phase']
  added: number
  error: string | null
}

export interface TransferHistoryDetail extends TransferJob {
  events: TransferAuditEvent[]
}

export interface TransferHistoryPage {
  items: TransferJob[]
  total: number
  accounts: { id: string; name: string }[]
  providers: string[]
}

/** POST /api/transfers body. `dest_playlist_id: null` creates a new playlist
 * named `dest_name` on the destination instead of copying into an existing
 * one. */
export interface StartTransferRequest {
  source_account: string
  source_playlist_id: string
  dest_account: string
  dest_playlist_id: string | null
  dest_name: string
  /** A new playlist's description. Omitted or null copies the source's;
   * an empty string creates it without one. */
  dest_description?: string | null
  /** Create the new playlist public. Private when omitted. */
  dest_public?: boolean
  /** Repair the destination's date-added order when a copied track is older
   * than tracks already there. Costs many extra writes; off by default. */
  preserve_order: boolean
}

export interface StartTransferResponse {
  job_id: string
}

export interface ResolveConflictRequest {
  key: string
  dest_id: string
}

/** POST /api/transfers/{id}/pause|resume|stop — `ok: false` when the action
 * doesn't apply to the job's current status (e.g. pausing one that isn't
 * running), rather than an HTTP error. */
export interface TransferControlResponse {
  ok: boolean
}

/** POST /api/transfers/preview: what a pasted playlist link resolves to. */
export interface TransferSourcePreview {
  account: string
  provider: string
  playlist_id: string
  name: string
  description: string
  count: number | null
  image: string
  external_url: string
}

/** The edition a cached match points at. Absent entirely when the service
 * gave no quality metadata for that id — which is not the same as CD. */
export interface ResolveCacheQuality {
  bit_depth?: number | null
  /** kHz (44.1, 96, 192). */
  sampling_rate?: number | null
  /** Tri-state: true, false, or null/absent when unknown. */
  hires?: boolean | null
  tier: 'hires' | 'cd' | 'unknown'
}

/** Counts behind the account's quality summary line. */
export interface ResolveCacheQualityTally {
  hires: number
  cd: number
  unknown: number
}

/** GET /api/resolve-cache: one provider's cached-mapping counts. */
export interface ResolveCacheProvider {
  id: string
  provider?: string
  name: string
  total: number
  /** Mappings a person set by hand in the transfer conflict editor. */
  manual: number
  /** "Searched, found nothing" entries. Sticky until removed, so a track that
   * missed once never gets searched again. */
  unmatched: number
  /** Unmatched uploads mapped to the plain original song by the same artist. */
  original: number
  quality?: ResolveCacheQualityTally
}

/** One cached `name|artist -> catalog id` mapping. */
export interface ResolveCacheEntry {
  validation_error?: string
  key: string
  name: string
  artist: string
  /** Empty for an unmatched entry. */
  target_id: string
  manual: boolean
  /** True when matched via opt-in original-song fallback. */
  original: boolean
  /** Empty when there is no id to link to. */
  url: string
  /** The edition `target_id` resolves to, when the cache knows it. */
  quality?: ResolveCacheQuality
  /** True when the matcher resolved this row by ISRC. */
  isrc?: boolean
}

export interface ResolveCachePage {
  /** Rows matching the filter BEFORE paging, for the page counter. */
  total: number
  entries: ResolveCacheEntry[]
}

export type ResolveCacheKind = 'all' | 'manual' | 'unmatched' | 'original' | 'cd'

export interface ClearUnmatchedResponse {
  removed: number
}

export type ImportSourceKind = 'text' | 'file' | 'url'
export type ImportStatus =
  | 'parsing'
  | 'matching'
  | 'ready'
  | 'creating'
  | 'paused'
  | 'done'
  | 'failed'
  | 'cancelled'
export type TrackDecision = 'auto' | 'approved' | 'selected' | 'skipped' | 'unmatched'
export type ParseStatus = 'parsed' | 'warning' | 'invalid' | 'skipped'

export interface ImportJob {
  id: string
  status: ImportStatus
  source_kind: ImportSourceKind
  source_provider?: string
  source_account?: string
  source_url?: string
  source_name?: string
  source_description?: string
  destination_account: string
  destination_playlist_id?: string
  destination_name: string
  destination_description: string
  destination_mode: string
  /** A created playlist is requested public. Always false when appending. */
  destination_public?: boolean
  created_at: string
  updated_at: string
  started_at?: string
  finished_at?: string
  error?: string
  total_tracks: number
  matched_tracks: number
  unmatched_tracks: number
  needs_review: number
  tracks_added: number
  tracks_skipped: number
  tracks_failed: number
}

export interface ImportTrack {
  import_id: string
  position: number
  source_track_id?: string
  source_isrc?: string
  title?: string
  artist?: string
  album?: string
  duration_ms?: number
  raw_text?: string
  parse_status: ParseStatus
  parse_warning?: string
  decision: TrackDecision
  resolved_target_id?: string
  resolved_method?: string
  score?: number
  write_status: string
  write_error?: string
}

export interface ImportSearchResult {
  id: string
  name: string
  artist: string
  album?: string
  duration_ms?: number
  image?: string
  external_url?: string
  is_playable?: boolean
}

export interface ImportCandidate {
  import_id: string
  position: number
  rank: number
  target_id: string
  title?: string
  artist?: string
  album?: string
  duration_ms?: number
  image?: string
  external_url?: string
  score?: number
  reason?: string
  selected: boolean
}

export interface ImportJobResponse {
  job: ImportJob
  tracks: ImportTrack[]
  // JSON object keys are always strings, even when the backend used int positions.
  candidates: Record<string, ImportCandidate[]>
}

export interface ImportListResponse {
  jobs: ImportJob[]
}
