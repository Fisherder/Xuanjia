import type { ConversationFile } from './conversation-files.ts';
import type { MaterialPreviewTarget } from './favorites.ts';

export type Data = Record<string, any>;
export type AnyRecord = Record<string, any>;
export type Mode = 'auto';
export type Panel = 'artifacts' | 'activity' | 'context' | 'files' | 'material';

export interface Message {
  id: number;
  role: string;
  content: string;
  created?: string;
  metadata: Data;
  cards?: Data[];
  parentMessageId?: number | null;
  branchIndex?: number;
  status?: string;
  reasoningTrace?: AnyRecord | null;
  toolCalls?: AnyRecord[];
  contextPills?: ContextPill[];
  artifactRevisionId?: string | null;
}

export interface PendingTurn {
  jobId: string;
  status: string;
  content: string;
  revision: number;
  delivery: string;
  acknowledgedAtBoundary?: boolean;
}

export interface Thread {
  id: string;
  title: string;
  status: string;
  pinned?: boolean;
  dojoId?: number | null;
  projectId?: string | null;
  moduleIndex?: number | null;
  activeLeafMessageId?: number | null;
  activeArtifactId?: string | null;
  activeArtifactRevision?: number | null;
  phase?: string;
  context?: Data;
  created?: string;
  updated?: string;
  archivedAt?: string | null;
  latestMessage?: string;
  messages?: Message[];
  pendingTurns?: PendingTurn[];
  harnessJobs?: Job[];
  lastEventSequence?: number;
}

export interface Job {
  id: string;
  threadId?: string;
  kind: string;
  status: string;
  title?: string;
  stage?: string;
  message?: string;
  error?: string;
  progress?: number;
  created?: string;
  updated?: string;
  executionId?: string;
  harnessRootJobId?: string;
  result?: Data;
  [key: string]: any;
}

export interface AutoValidationCheck {
  name?: string;
  id?: string;
  label?: string;
  status?: string;
  passed?: boolean;
  detail?: string;
}

export interface AutoValidationSummary {
  verified?: boolean;
  status?: 'PASS' | 'WARN' | 'FAIL' | 'BLOCK' | 'UNVERIFIED' | string;
  checkedAt?: string;
  durationMs?: number;
  summary?: string;
  message?: string;
  checks?: AutoValidationCheck[];
}

export interface LiveProgressState {
  stage: string;
  label: string;
  detail?: string;
  percent: number;
  stepIndex?: number;
  stepTotal?: number;
  artifactType?: string;
  title?: string;
  startedAt: number;
  retrying?: boolean;
  attempt?: number;
  maxAttempts?: number;
  nextAttemptAt?: string;
}

export interface Artifact {
  id: string;
  title: string;
  type: string;
  status: string;
  currentRevision: number;
  previewUrl?: string;
  downloadUrl?: string;
  autoValidation?: AutoValidationSummary | null;
  revision?: Data;
  revisions?: Data[];
  capabilities?: Data;
  dojoId?: number | null;
  moduleIndex?: number | null;
  readonlyCourse?: boolean;
  updated?: string;
  [key: string]: any;
}

export interface ActivityItem {
  id: string;
  jobId: string;
  runId: string;
  kind: string;
  title: string;
  status: string;
  content?: string;
  input?: any;
  output?: string;
  command?: string;
  cwd?: string;
  exitCode?: number;
  startedAt?: number;
  completedAt?: number;
  usage?: Data;
}

export interface Draft {
  learningPattern: '' | 'process-inquiry';
  text: string;
  mode: Mode;
  delivery: 'after-current' | 'next-step';
  sources: { id: string; name: string; type: string }[];
  skills: string[];
  artifactType: string;
}

export interface Upload {
  id: string;
  name: string;
  state: 'uploading' | 'error';
  error?: string;
}

export interface WorkspaceState {
  booting: boolean;
  loadingThread: boolean;
  busy: boolean;
  online: boolean;
  threads: Thread[];
  thread: Thread | null;
  context: Data;
  jobs: Job[];
  events: Record<string, Data[]>;
  selectedJob: string | null;
  artifacts: Artifact[];
  openArtifacts: string[];
  selectedArtifact: string | null;
  artifactDetails: Record<string, Artifact>;
  previews: Record<string, string>;
  materials: Data[];
  skills: Data[];
  draft: Draft;
  uploads: Upload[];
  selectedFile: ConversationFile | null;
  selectedMaterial: MaterialPreviewTarget | null;
  panel: Panel;
  panelOpen: boolean;
  sidebarOpen: boolean;
  taskCenter: boolean;
  resourceOverview: boolean;
  resourceOverviewCategory: 'all' | 'favorites';
  libraryView: boolean;
  modal: 'search' | 'settings' | 'sources' | 'skills' | null;
  error: string | null;
  notice: string | null;
  threadFilter: string;
  archived: boolean;
}

export const terminal = (job: Job) => ['SUCCEEDED', 'FAILED', 'CANCELED'].includes(job.status);

export const hasOnlyMaterialSources = (sources: Draft['sources']) =>
  sources.length > 0 && sources.every((source) => source.type === 'material');

export const statusLabels: Record<string, string> = {
  WAITING_INPUT: '待回答',
  QUEUED: '等待执行',
  RUNNING: '执行中',
  CANCEL_REQUESTED: '正在停止',
  SUCCEEDED: '已完成',
  FAILED: '未完成',
  CANCELED: '已停止',
  NEEDS_REVIEW: '待审阅',
  DRAFT: '草稿',
  PUBLISHED: '已发布',
  GENERATING: '生成中',
  completed: '已完成',
  running: '执行中',
  failed: '未完成',
  cancelled: '已停止',
  incomplete: '记录不完整',
};

export const typeLabels: Record<string, string> = {
  'learning-flow': '流程探究式学习',
  simulation: '交互演示',
  'slide-deck': '课件',
  'interactive-lesson': '互动课件',
  coding: '安全编程题',
  'ctf-challenge': '攻防靶机题',
  practice: '实践题',
  'question-set': '实践题',
  quiz: '随堂测验',
  'lesson-plan': '教案',
  'attack-defense-scene': '攻防演示',
  debate: 'AI 辩论',
  assessment: '评分方案',
  'hybrid-rubric': '双轨评分方案',
  'grade-sheet': '批改成绩单',
  'learning-path': '学习路径',
  'agent.chat': '智能体任务',
  'artifact.revise': '局部修改',
  'candidate.generate': '生成内容',
};

export function dateLabel(value?: string) {
  if (!value) return '';
  const date = new Date(value.endsWith('Z') || /[+-]\d\d:\d\d$/.test(value) ? value : value + 'Z');
  return Number.isNaN(date.getTime())
    ? ''
    : date.toLocaleString('zh-CN', {
        month: 'numeric',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      });
}

export type TurnStatus = 'streaming' | 'completed' | 'aborted' | 'failed';

export type ContextPillKind =
  | 'course'
  | 'module'
  | 'challenge'
  | 'artifact'
  | 'standard'
  | 'material'
  | 'library-item'
  | 'analytics'
  | 'environment'
  | 'field';

export interface ContextPill {
  kind: ContextPillKind;
  id: string;
  label: string;
  sublabel?: string;
  dojoId?: number;
  dojoRef?: string;
  moduleIndex?: number;
  version?: number;
  revision?: number;
  locked?: boolean;
  status?: string;
  raw?: AnyRecord;
}

export interface ActiveSkillCapsule {
  id: string;
  slash: string;
  label: string;
  artifactType?: string;
  learningPattern?: '' | 'process-inquiry';
  executionMode?: string;
  questionType?: string;
  exerciseMode?: 'CONTAINER' | 'SIMULATION' | 'HYBRID';
  builtinName?: string;
  isCustom?: boolean;
}

export interface ReasoningStep {
  id: string;
  kind:
    | 'thinking'
    | 'material_retrieve'
    | 'standards_resolve'
    | 'tool_call'
    | 'artifact_build'
    | 'lint_check'
    | 'sandbox_verify';
  title: string;
  detail?: string;
  status: 'running' | 'completed' | 'failed' | 'aborted';
  startedAtMs: number;
  endedAtMs?: number;
  durationMs?: number;
  exitCode?: number | null;
  jobId?: string;
  sourceMaterial?: {
    id: string;
    title: string;
    pageRange?: string;
    pageNumber?: number;
    kind?: 'material' | 'library';
  };
  standardsDigest?: string;
  meta?: AnyRecord;
}

export interface ReasoningTrace {
  traceId?: string;
  startedAtMs: number;
  completedAtMs?: number;
  durationSec?: number;
  streamingSummary: string;
  rawThinkingText: string;
  steps: ReasoningStep[];
  collapsed?: boolean;
  hasBuildActions?: boolean;
  failedStepIndex?: number;
  retryJobId?: string;
}

export interface ArtifactRevisionBinding {
  artifactId: string;
  revisionId?: string;
  revisionNumber: number;
  title: string;
  artifactType: string;
  status?: string;
  previewUrl?: string;
  downloadUrl?: string;
  autoOpenCanvas?: boolean;
  autoValidation?: AutoValidationSummary | null;
  summary?: string;
  streamingLineCount?: number;
  isStreamingWrite?: boolean;
}

export interface BlueprintOutlineItem {
  index: number;
  id: string;
  kind: string;
  kindLabel: string;
  title: string;
  metaLabel: string;
  difficulty?: 'L1' | 'L2' | 'L3';
  enabled: boolean;
  status?: 'pending' | 'running' | 'completed' | 'failed';
  artifactId?: string;
  jobId?: string;
  error?: string;
}

export interface CoCreationBlueprint {
  id?: string;
  batchId?: string;
  title: string;
  summary?: string;
  status: 'planning' | 'building' | 'completed' | 'partial_failed';
  items: BlueprintOutlineItem[];
  dojoId?: number | null;
  moduleIndex?: number | null;
}

export interface UploadCardItem {
  id: string;
  materialId?: string;
  name: string;
  mimeType?: string;
  size?: number;
  progress?: number;
  state: 'uploading' | 'indexing' | 'ready' | 'error';
  error?: string;
  thumbnailUrl?: string;
  isArchive?: boolean;
  archiveTree?: string[];
  archivePackage?: AnyRecord;
  gradingKind?: 'student_submissions_archive' | 'gradebook_sheet' | 'ctf_package' | string;
  summaryLabel?: string;
  studentCount?: number;
  unitCount?: number;
  inferredAssignmentKey?: string;
  pastedFullText?: string;
  abort?: () => void;
}

export interface GradeSheetColumn {
  key: string;
  groupKey?: string;
  groupTitle?: string;
  title: string;
  minScore?: number;
  maxScore?: number;
  linkedChallengeId?: string | number | null;
  qdbColIndex?: number | null;
  publishedToStudents?: boolean;
}

export interface GradeSheetPlatformProgress {
  solved?: number;
  total?: number;
  challengeSolved?: boolean;
  attempts?: number;
  label?: string;
}

export interface GradeSheetAttention {
  flag?: string;
  note?: string;
}

export interface GradeSheetFileInfo {
  name: string;
  words?: number;
  images?: number;
  excerpt?: string;
  previewText?: string;
  path?: string;
}

export interface GradeSheetRow {
  studentNumber: string;
  studentName: string;
  userId?: number | null;
  rosterStatus?: string;
  platformProgress?: GradeSheetPlatformProgress;
  scores: Record<string, number | null>;
  deltas?: Record<string, number>;
  statuses?: Record<string, string>;
  attention?: GradeSheetAttention;
  comment?: string;
  files?: GradeSheetFileInfo[];
}

export interface GradeSheetStats {
  rosterTotal?: number;
  submittedCount?: number;
  missingCount?: number;
  attentionCount?: number;
  orphanCount?: number;
  columnAverages?: Record<string, number>;
}

export interface GradeSheetData {
  schemaVersion?: string;
  title?: string;
  dojoId?: number | null;
  dojoRef?: string | null;
  dojoName?: string;
  ruleSummary?: string;
  savedToGradebook?: boolean;
  publishedToStudents?: boolean;
  gradebookId?: string | number | null;
  revision?: number;
  deltaSummary?: string;
  stats?: GradeSheetStats;
  columns: GradeSheetColumn[];
  rows: GradeSheetRow[];
  exportUrls?: {
    xls?: string;
    xlsx?: string;
    csv?: string;
  };
}

export interface MessageNodeView {
  id: number;
  parentId: number | null;
  childrenIds: number[];
  activeChildIndex: number;
  branchIndex: number;
  role: 'user' | 'assistant' | 'system';
  content: string;
  status: TurnStatus;
  reasoningTrace: ReasoningTrace | null;
  liveProgress?: LiveProgressState | null;
  contextPills: ContextPill[];
  uploads?: UploadCardItem[];
  artifactBindings: ArtifactRevisionBinding[];
  deliverableFiles?: ConversationFile[];
  blueprint?: CoCreationBlueprint | null;
  feedback?: 'positive' | 'negative' | null;
  metadata: AnyRecord;
  cards?: AnyRecord[];
  createdAt?: string;
}

export type MessageNode = MessageNodeView;

export interface VisiblePathItem {
  node: MessageNodeView;
  siblingIndex: number;
  siblingCount: number;
}

export interface ConversationTreeState {
  threadId: string | null;
  nodesById: Record<number, MessageNodeView>;
  messagesById: Record<number, MessageNodeView>;
  rootIds: number[];
  rootChildrenIds: number[];
  activeRootIndex: number;
  activeLeafId: number | null;
}

export interface ServerMessageRow {
  id: number;
  parentMessageId?: number | null;
  parent_message_id?: number | null;
  branchIndex?: number;
  branch_index?: number;
  role: string;
  content: string;
  status?: string;
  reasoningTrace?: AnyRecord | null;
  reasoning_trace_json?: AnyRecord | null;
  toolCalls?: AnyRecord[];
  tool_calls_json?: AnyRecord[];
  contextPills?: ContextPill[];
  context_pills_json?: ContextPill[];
  artifactRevisionId?: string | null;
  artifact_revision_id?: string | null;
  metadata?: AnyRecord;
  cards?: AnyRecord[];
  created?: string;
}

export interface CourseModuleItem {
  moduleIndex: number;
  id: string;
  name: string;
  description?: string;
}

export interface AuthoringStandardLayer {
  id: string;
  level: 'global' | 'type' | 'course' | 'course-type' | 'assignment';
  version: string;
  title: string;
  sha256?: string;
  lockedClauses: string[];
  markdownBody?: string;
}

export interface CourseProjectItem {
  id: string;
  dojoId: number;
  referenceId: string;
  name: string;
  description?: string;
  iconColor: string;
  customInstructions: string;
  pinnedMaterialIds: string[];
  hasLiveRun?: boolean;
  readonlyCourse?: boolean;
  inviteCode?: string;
  modules: CourseModuleItem[];
  lockedStandards: AuthoringStandardLayer[];
  standardsDigest?: string;
  materialCount?: number;
  threadCount?: number;
}

export interface PendingTurnItem {
  jobId: string;
  content: string;
  revision: number;
  status: string;
  delivery?: 'after-current' | 'next-step';
}

export interface EditableVirtualFile {
  path: string;
  label: string;
  language: string;
  content: string;
  isPrivate?: boolean;
  readOnly?: boolean;
}

export interface AnchorRect {
  top: number;
  left: number;
  bottom: number;
  width: number;
}

export interface CanvasSelectionAnchor {
  filePath: string;
  startLine: number;
  endLine: number;
  selectedText: string;
  prefixContext: string[];
  suffixContext: string[];
  rect: AnchorRect;
  anchorRect?: AnchorRect;
}

export type TextSelectionAnchor = CanvasSelectionAnchor;

export interface DiffHunkItem {
  id: string;
  type: 'same' | 'add' | 'del';
  lines: string[];
  startLineNo: number;
}

export interface QuickPolishAction {
  id: string;
  label: string;
  instruction: string;
}

export interface VerifyStageItem {
  id: string;
  stage: string;
  title: string;
  status: 'PENDING' | 'RUNNING' | 'PASS' | 'WARN' | 'FAIL' | 'BLOCK';
  detail?: string;
  stdoutExcerpt?: string;
  durationMs?: number;
}

export interface SandboxVerifyReportView {
  status: 'IDLE' | 'RUNNING' | 'PASS' | 'WARN' | 'FAIL' | 'BLOCK';
  durationMs?: number;
  standardsDigest?: string;
  runtimeProfile?: string;
  stages: VerifyStageItem[];
  diagnosticPrompt?: string | null;
}

export type CanvasViewMode = 'edit' | 'preview';
export type PreviewLensMode = 'teacher' | 'student';
export type StudentPreviewLens = 'teacher_xray' | 'student_live' | 'tutor_boundary_sim';

export type ActiveModalKind =
  | null
  | 'search'
  | 'library'
  | 'settings'
  | 'project-instructions'
  | 'project-files'
  | 'delete-thread';

export type LibraryFilterTab = 'favorites' | 'all' | 'courseware' | 'demos' | 'practice' | 'materials';
export type SettingsModalTab = 'appearance' | 'shortcuts' | 'skills' | 'archived';

export interface ArchiveUndoToast {
  threadId: string;
  title: string;
  expiresAt: number;
}

export interface CanvasOpenTarget {
  kind: 'artifact' | 'file' | 'material';
  artifactId?: string;
  revisionNumber?: number;
  viewMode?: CanvasViewMode;
  selectedStudentNumber?: string | null;
  file?: ConversationFile;
  material?: MaterialPreviewTarget;
}

export type ThemeAppearance = 'light' | 'dark' | 'system';
export type MotionMode = 'full' | 'reduced';
export type ViewportTier = 'desktop-wide' | 'desktop-compact' | 'tablet' | 'mobile';
export type ConnectionHealth = 'online' | 'reconnecting' | 'rate_limited' | 'offline';

export type ShortcutActionId =
  | 'search'
  | 'newChat'
  | 'toggleSidebar'
  | 'toggleCanvas'
  | 'focusComposer'
  | 'copyLatestReply'
  | 'copyLatestCode'
  | 'nextDiffHunk'
  | 'prevDiffHunk'
  | 'openShortcuts';

export type ShortcutBindingMap = Record<ShortcutActionId, string[]>;

export interface SearchThreadHit {
  threadId: string;
  title: string;
  projectId?: string | null;
  dojoId?: number | null;
  projectName?: string;
  updated?: string;
  isLive?: boolean;
  messageId?: number | null;
  headlineHtml?: string;
  snippet?: string;
}

export interface TutorPreviewMessage {
  id: string;
  role: 'student' | 'tutor';
  content: string;
  policyBlocked?: boolean;
  createdAt: string;
}

export interface PublishScheduleOptions {
  availableFrom?: string | null;
  dueAt?: string | null;
  answerVisibility?: 'AFTER_SUBMISSION' | 'AFTER_DUE' | 'NEVER' | 'IMMEDIATE';
  hasExistingSubmissions?: boolean;
}

export interface UserWorkspaceProfile {
  id: string;
  name: string;
  role: string;
  avatarUrl?: string;
  currentSpace: string;
  spaces: { id: string; label: string; href: string; active?: boolean }[];
  links: { id: string; label: string; href: string }[];
  logoutHref: string;
}

export type SSEEventType =
  | 'session.meta'
  | 'reasoning.start'
  | 'reasoning.delta'
  | 'reasoning.done'
  | 'tool.call'
  | 'tool.progress'
  | 'tool.result'
  | 'message.delta'
  | 'message.done'
  | 'canvas.open'
  | 'canvas.patch'
  | 'canvas.revision_created'
  | 'verify.lint'
  | 'verify.sandbox_result'
  | 'stream.aborted'
  | 'stream.error'
  | 'stream.reconnect';
