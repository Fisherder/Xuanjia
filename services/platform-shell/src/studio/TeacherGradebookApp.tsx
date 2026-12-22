import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  AlertTriangle,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Circle,
  Clock,
  Download,
  FileSpreadsheet,
  FileText,
  Globe,
  Loader2,
  RefreshCw,
  Search,
  Sparkles,
  Table2,
  Upload,
  Users,
  X,
} from 'lucide-react';
import { ESCAPE_LEVEL } from '../../../../packages/xuanjia-ui-kernel/index.ts';
import {
  apiJson,
  escStack,
  getCsrfNonce,
  isPreviewStudentActive,
  toastQueue,
} from '../shared/runtime.ts';

export interface TeacherGradebookAppProps {
  mode?: 'global' | 'course';
  dojoRef?: string;
  challengeId?: number;
  rubricVersionId?: string;
}

interface CourseSummary {
  dojoId: number;
  referenceId: string;
  name: string;
  studentCount: number;
  columnCount: number;
  publishedColumnCount: number;
  avgPlatformSolved: number;
  totalChallenges: number;
  hasTemplate: boolean;
}

interface GradeColumn {
  id: string;
  groupKey: string;
  groupTitle: string;
  columnKey: string;
  title: string;
  minScore: number;
  maxScore: number;
  weight: number;
  linkedChallengeId: number | null;
  qdbColIndex: number | null;
  sortOrder: number;
  publishedToStudents: boolean;
  publishedAt: string | null;
  sourceArtifactId: string | null;
}

interface GradeColumnGroup {
  groupKey: string;
  groupTitle: string;
  publishedToStudents: boolean;
  partiallyPublished: boolean;
  columnIds: string[];
  columns: GradeColumn[];
}

interface SubmissionFilePreview {
  name: string;
  words?: number | null;
  images?: number | null;
  excerpt?: string | null;
}

interface GradeEntry {
  id: string;
  columnId: string;
  columnKey: string;
  score: number | null;
  status: string;
  attentionFlag: string;
  attentionNote: string;
  comment: string;
  submissionFiles: SubmissionFilePreview[];
  platformSnapshot: Record<string, any> | null;
  updatedAt: string | null;
  updatedBy: number | null;
}

interface PlatformProgress {
  solved: number;
  total: number;
  ratio: number;
  linked: boolean;
  label: string;
}

interface StudentGradeRow {
  seqNo: number | null;
  studentNumber: string;
  studentName: string;
  userId: number | null;
  username: string | null;
  rosterSource: string;
  rosterStatus: string;
  isOrphan: boolean;
  platformProgress: PlatformProgress;
  scores: Record<string, number | null>;
  entries: Record<string, GradeEntry>;
  averageScore: number | null;
  publishedAverageScore?: number | null;
  missingCount: number;
  unconfirmedCount: number;
  attentionCount: number;
  hasMissing: boolean;
  hasUnconfirmed: boolean;
  hasAttention: boolean;
}

interface GradebookStats {
  studentCount: number;
  inRosterCount: number;
  orphanCount: number;
  columnCount: number;
  groupCount: number;
  publishedColumnCount: number;
  missingStudentCount: number;
  attentionStudentCount: number;
  unconfirmedStudentCount: number;
  avgPlatformSolved: number;
  totalChallenges: number;
}

interface GradebookTemplateMeta {
  gradebookId: string;
  filename: string;
  format: string;
  studentCount: number;
  hasOriginalXls: boolean;
  courseMeta: Record<string, any> | null;
}

interface GradebookPayload {
  dojo: { dojoId: number; referenceId: string; name: string };
  columns: GradeColumn[];
  columnGroups: GradeColumnGroup[];
  students: StudentGradeRow[];
  stats: GradebookStats;
  gradebookTemplate: GradebookTemplateMeta | null;
}

interface StudentDrawerColumn {
  entryId: string | null;
  columnId: string;
  columnKey: string;
  title: string;
  minScore: number;
  maxScore: number;
  score: number | null;
  status: string;
  comment: string;
  attentionFlag: string;
  attentionNote: string;
  submissionFiles: SubmissionFilePreview[];
  platformSnapshot: Record<string, any> | null;
  updatedAt: string | null;
}

interface StudentDrawerAssignment {
  groupKey: string;
  groupTitle: string;
  publishedToStudents: boolean;
  columns: StudentDrawerColumn[];
}

interface PlatformChallengeRow {
  challengeId: number;
  id: string;
  name: string;
  moduleIndex: number;
  moduleName: string;
  solved: boolean;
  status: string;
  correctSubmissions: number;
  incorrectSubmissions: number;
  firstSolvedAt: string | null;
  attempts: number;
  assessments: Array<Record<string, any>>;
}

interface StudentDetailPayload {
  dojo: { dojoId: number; referenceId: string; name: string };
  student: StudentGradeRow;
  assignments: StudentDrawerAssignment[];
  platformChallenges: PlatformChallengeRow[];
}

type StatusFilter = 'all' | 'missing' | 'attention' | 'unconfirmed';
type ViewMode = 'summary' | 'assignment';
type OpenPopover = null | 'course' | 'publish' | 'export' | 'assignment';

const GRADEBOOK_STYLES = `
.xj-gb-root {
  display: flex;
  flex-direction: column;
  gap: 12px;
  color: var(--cgpt-text-primary);
  font-family: var(--cgpt-font-sans);
  min-width: 0;
}
.xj-gb-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 6px 0;
}
.xj-gb-toolbar-left,
.xj-gb-toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}
.xj-gb-popover-wrap {
  position: relative;
  display: inline-flex;
}
.xj-gb-popover {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: var(--cgpt-z-popover, 70);
  min-width: 240px;
  max-width: 340px;
  padding: 6px;
  border-radius: var(--cgpt-radius-menu, 12px);
  border: 1px solid var(--cgpt-border-default);
  background: var(--cgpt-bg-elevated);
  box-shadow: var(--cgpt-shadow-popover);
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.xj-gb-popover.is-right {
  left: auto;
  right: 0;
}
.xj-gb-popover-head {
  padding: 6px 10px 4px;
  font-size: 12px;
  font-weight: 500;
  color: var(--cgpt-text-tertiary);
}
.xj-gb-popover-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  padding: 8px 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--cgpt-text-primary);
  font-size: 13px;
  text-align: left;
  text-decoration: none;
  cursor: pointer;
}
.xj-gb-popover-item:hover:not(:disabled) {
  background: var(--cgpt-bg-hover);
  color: var(--cgpt-text-primary);
  text-decoration: none;
}
.xj-gb-popover-item:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.xj-gb-popover-item.is-active {
  background: var(--cgpt-bg-active);
  font-weight: 600;
}
.xj-gb-popover-item-main {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.xj-gb-popover-item-sub {
  font-size: 11.5px;
  color: var(--cgpt-text-tertiary);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.xj-gb-popover-divider {
  height: 1px;
  margin: 4px 6px;
  background: var(--cgpt-border-subtle);
}
.xj-gb-popover-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 6px 6px 2px;
  border-top: 1px solid var(--cgpt-border-subtle);
  margin-top: 4px;
}
.xj-gb-search {
  position: relative;
  display: inline-flex;
  align-items: center;
  height: 32px;
  padding: 0 10px;
  border-radius: 9999px;
  border: 1px solid var(--cgpt-border-default);
  background: var(--cgpt-bg-primary);
  gap: 6px;
  min-width: 180px;
}
.xj-gb-search:focus-within {
  border-color: var(--cgpt-border-strong);
}
.xj-gb-search input {
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--cgpt-text-primary);
  font-size: 13px;
  width: 140px;
  min-width: 0;
}
.xj-gb-search input::placeholder {
  color: var(--cgpt-text-tertiary);
}
.xj-gb-search-clear {
  border: 0;
  background: transparent;
  color: var(--cgpt-text-tertiary);
  cursor: pointer;
  padding: 2px;
  display: inline-flex;
  border-radius: 9999px;
}
.xj-gb-search-clear:hover {
  color: var(--cgpt-text-primary);
  background: var(--cgpt-bg-hover);
}
.xj-gb-pills {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}
.xj-gb-pill-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 11px;
  border-radius: 9999px;
  border: 1px solid var(--cgpt-border-subtle);
  background: transparent;
  color: var(--cgpt-text-secondary);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.xj-gb-pill-btn:hover {
  background: var(--cgpt-bg-hover);
  color: var(--cgpt-text-primary);
}
.xj-gb-pill-btn.is-active {
  background: var(--cgpt-bg-active);
  color: var(--cgpt-text-primary);
  border-color: var(--cgpt-border-strong);
}
.xj-gb-pill-count {
  font-size: 11.5px;
  color: var(--cgpt-text-tertiary);
}
.xj-gb-pill-btn.is-active .xj-gb-pill-count {
  color: var(--cgpt-text-secondary);
}
.xj-gb-seg {
  display: inline-flex;
  align-items: center;
  padding: 2px;
  border-radius: 9999px;
  border: 1px solid var(--cgpt-border-subtle);
  background: var(--cgpt-bg-sidebar);
}
.xj-gb-seg-btn {
  height: 26px;
  padding: 0 10px;
  border: 0;
  border-radius: 9999px;
  background: transparent;
  color: var(--cgpt-text-secondary);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
}
.xj-gb-seg-btn.is-active {
  background: var(--cgpt-bg-elevated);
  color: var(--cgpt-text-primary);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}
.xj-gb-stats-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 0 2px;
  font-size: 12.5px;
  color: var(--cgpt-text-secondary);
  font-variant-numeric: tabular-nums;
}
.xj-gb-stats-items {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.xj-gb-stats-items strong {
  color: var(--cgpt-text-primary);
  font-weight: 600;
}
.xj-gb-stats-dot {
  color: var(--cgpt-text-tertiary);
}
.xj-gb-table-shell {
  border: 1px solid var(--cgpt-border-subtle);
  border-radius: var(--cgpt-radius-card, 14px);
  background: var(--cgpt-bg-primary);
  overflow: hidden;
}
.xj-gb-table-scroll {
  overflow: auto;
  max-height: calc(100vh - 230px);
  min-height: 240px;
}
.xj-gb-table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
.xj-gb-table thead th {
  position: sticky;
  top: 0;
  z-index: 4;
  background: var(--cgpt-table-header-bg);
  color: var(--cgpt-text-secondary);
  font-weight: 500;
  font-size: 12px;
  padding: 9px 10px;
  border-bottom: 1px solid var(--cgpt-border-subtle);
  border-right: 1px solid var(--cgpt-table-divider);
  white-space: nowrap;
  text-align: center;
}
.xj-gb-table thead tr.is-sub-row th {
  top: 34px;
  padding: 6px 8px;
  font-size: 11.5px;
  color: var(--cgpt-text-tertiary);
}
.xj-gb-table thead th:last-child,
.xj-gb-table tbody td:last-child {
  border-right: 0;
}
.xj-gb-table thead th.is-left,
.xj-gb-table tbody td.is-left {
  text-align: left;
}
.xj-gb-table th.is-sticky-col-1,
.xj-gb-table td.is-sticky-col-1 {
  position: sticky;
  left: 0;
  z-index: 3;
  min-width: 116px;
  max-width: 136px;
}
.xj-gb-table th.is-sticky-col-2,
.xj-gb-table td.is-sticky-col-2 {
  position: sticky;
  left: 116px;
  z-index: 3;
  min-width: 96px;
  max-width: 132px;
  box-shadow: 1px 0 0 var(--cgpt-border-subtle);
}
.xj-gb-table thead th.is-sticky-col-1,
.xj-gb-table thead th.is-sticky-col-2 {
  z-index: 6;
}
.xj-gb-table tbody td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--cgpt-table-divider);
  border-right: 1px solid var(--cgpt-table-divider);
  background: var(--cgpt-bg-primary);
  color: var(--cgpt-text-primary);
  vertical-align: middle;
}
.xj-gb-table tbody tr:last-child td {
  border-bottom: 0;
}
.xj-gb-table tbody tr:hover td {
  background: var(--cgpt-table-row-hover);
}
.xj-gb-table tbody tr:hover td.is-sticky-col-1,
.xj-gb-table tbody tr:hover td.is-sticky-col-2 {
  background: var(--cgpt-bg-sidebar);
}
.xj-gb-table tbody tr.is-selected td {
  background: var(--cgpt-table-row-selected);
}
.xj-gb-sid {
  font-family: var(--cgpt-font-mono);
  font-size: 12.5px;
  color: var(--cgpt-text-secondary);
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.xj-gb-orphan-mark {
  display: inline-flex;
  align-items: center;
  padding: 0 5px;
  height: 16px;
  border-radius: 9999px;
  font-family: var(--cgpt-font-sans);
  font-size: 10.5px;
  white-space: nowrap;
  flex-shrink: 0;
  background: var(--cgpt-status-warn-soft);
  color: var(--cgpt-status-warn);
}
.xj-gb-name-btn {
  border: 0;
  background: transparent;
  padding: 0;
  color: var(--cgpt-text-primary);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  text-align: left;
}
.xj-gb-name-btn:hover {
  color: var(--cgpt-accent-brand);
}
.xj-gb-progress-cell {
  min-width: 118px;
  white-space: nowrap;
}
.xj-gb-progress-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
}
.xj-gb-progress-bar {
  width: 44px;
  height: 5px;
  border-radius: 9999px;
  background: var(--cgpt-mastery-track);
  overflow: hidden;
  flex-shrink: 0;
}
.xj-gb-progress-bar > i {
  display: block;
  height: 100%;
  background: var(--cgpt-accent-brand);
  border-radius: 9999px;
}
.xj-gb-progress-label {
  font-size: 12px;
  color: var(--cgpt-text-secondary);
}
.xj-gb-progress-unlinked {
  font-size: 12px;
  color: var(--cgpt-text-tertiary);
}
.xj-gb-pub-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
  vertical-align: middle;
}
.xj-gb-pub-dot.is-published {
  background: var(--cgpt-accent-brand);
}
.xj-gb-pub-dot.is-partial {
  background: var(--cgpt-status-warn);
}
.xj-gb-pub-dot.is-unpublished {
  border: 1.5px solid var(--cgpt-text-tertiary);
  background: transparent;
}
.xj-gb-group-th-inner {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.xj-gb-score-td {
  text-align: center;
  padding: 4px 6px !important;
  min-width: 64px;
}
.xj-gb-score-btn {
  width: 100%;
  min-height: 28px;
  padding: 2px 6px;
  border-radius: 6px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--cgpt-text-primary);
  font-size: 13px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
}
.xj-gb-score-btn:hover {
  background: var(--cgpt-bg-hover);
  border-color: var(--cgpt-border-subtle);
}
.xj-gb-score-input {
  width: 60px;
  height: 26px;
  padding: 0 6px;
  border-radius: 6px;
  border: 1.5px solid var(--cgpt-accent-brand);
  background: var(--cgpt-bg-primary);
  color: var(--cgpt-text-primary);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  text-align: center;
  outline: 0;
}
.xj-gb-badge-missing {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 9999px;
  font-size: 11.5px;
  font-weight: 500;
  background: var(--cgpt-bg-composer);
  color: var(--cgpt-text-tertiary);
}
.xj-gb-badge-draft {
  display: inline-flex;
  align-items: center;
  padding: 1px 5px;
  border-radius: 9999px;
  font-size: 10.5px;
  white-space: nowrap;
  flex-shrink: 0;
  background: var(--cgpt-status-info-soft);
  color: var(--cgpt-tool-pill-fg);
}
.xj-gb-badge-warn {
  display: inline-flex;
  align-items: center;
  color: var(--cgpt-status-warn);
}
.xj-gb-avg-cell {
  text-align: center;
  font-weight: 600;
  min-width: 72px;
}
.xj-gb-comment-preview {
  max-width: 300px;
  font-size: 12.5px;
  color: var(--cgpt-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.xj-gb-switch {
  position: relative;
  width: 34px;
  height: 20px;
  border-radius: 9999px;
  border: 0;
  background: var(--cgpt-border-strong);
  cursor: pointer;
  transition: background-color 140ms ease;
  flex-shrink: 0;
  padding: 0;
}
.xj-gb-switch[aria-checked="true"] {
  background: var(--cgpt-accent-brand);
}
.xj-gb-switch::after {
  content: "";
  position: absolute;
  top: 2px;
  left: 2px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #ffffff;
  transition: transform 140ms ease;
}
.xj-gb-switch[aria-checked="true"]::after {
  transform: translateX(14px);
}
.xj-gb-switch:disabled {
  opacity: 0.5;
  cursor: progress;
}
.xj-gb-empty {
  padding: 48px 24px;
  border-radius: var(--cgpt-radius-card, 14px);
  border: 1px solid var(--cgpt-border-subtle);
  background: var(--cgpt-bg-primary);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  text-align: center;
}
.xj-gb-empty-icon {
  color: var(--cgpt-text-tertiary);
}
.xj-gb-empty h3 {
  margin: 0;
  font-size: 15.5px;
  font-weight: 600;
  color: var(--cgpt-text-primary);
}
.xj-gb-empty-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 4px;
}
.xj-gb-drawer-backdrop {
  position: fixed;
  inset: 0;
  z-index: 200;
  background: var(--cgpt-bg-scrim);
  display: flex;
  justify-content: flex-end;
}
.xj-gb-drawer {
  width: min(640px, 94vw);
  height: 100%;
  background: var(--cgpt-bg-primary);
  border-left: 1px solid var(--cgpt-border-default);
  display: flex;
  flex-direction: column;
  box-shadow: -8px 0 30px rgba(0, 0, 0, 0.14);
}
.xj-gb-drawer-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 20px;
  border-bottom: 1px solid var(--cgpt-border-subtle);
}
.xj-gb-drawer-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.xj-gb-drawer-title-row h2 {
  margin: 0;
  font-size: 16.5px;
  font-weight: 600;
  color: var(--cgpt-text-primary);
}
.xj-gb-drawer-meta {
  margin-top: 4px;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--cgpt-text-secondary);
  font-variant-numeric: tabular-nums;
}
.xj-gb-drawer-body {
  flex: 1;
  overflow-y: auto;
  padding: 18px 20px 28px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.xj-gb-drawer-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.xj-gb-drawer-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.xj-gb-drawer-section-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--cgpt-text-primary);
}
.xj-gb-assign-card {
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid var(--cgpt-border-subtle);
  background: var(--cgpt-bg-sidebar);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.xj-gb-assign-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.xj-gb-assign-card-head strong {
  font-size: 14px;
  font-weight: 600;
  color: var(--cgpt-text-primary);
}
.xj-gb-attention-banner {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--cgpt-status-warn-soft);
  color: var(--cgpt-status-warn);
  font-size: 12.5px;
  line-height: 1.5;
}
.xj-gb-edit-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
.xj-gb-score-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 110px;
}
.xj-gb-score-field label {
  font-size: 12px;
  color: var(--cgpt-text-secondary);
}
.xj-gb-score-field input {
  height: 32px;
  padding: 0 10px;
  border-radius: 8px;
  border: 1px solid var(--cgpt-border-default);
  background: var(--cgpt-bg-primary);
  color: var(--cgpt-text-primary);
  font-size: 13.5px;
  font-variant-numeric: tabular-nums;
}
.xj-gb-comment-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.xj-gb-comment-field label {
  font-size: 12px;
  color: var(--cgpt-text-secondary);
}
.xj-gb-comment-field textarea {
  width: 100%;
  min-height: 64px;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--cgpt-border-default);
  background: var(--cgpt-bg-primary);
  color: var(--cgpt-text-primary);
  font-size: 13px;
  line-height: 1.5;
  resize: vertical;
  font-family: var(--cgpt-font-sans);
}
.xj-gb-file-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.xj-gb-file-item {
  border-radius: 8px;
  border: 1px solid var(--cgpt-border-subtle);
  background: var(--cgpt-bg-primary);
  overflow: hidden;
}
.xj-gb-file-btn {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border: 0;
  background: transparent;
  color: var(--cgpt-text-primary);
  font-size: 12.5px;
  cursor: pointer;
  text-align: left;
}
.xj-gb-file-btn:hover {
  background: var(--cgpt-bg-hover);
}
.xj-gb-file-excerpt {
  margin: 0;
  padding: 10px 12px;
  border-top: 1px solid var(--cgpt-border-subtle);
  background: var(--cgpt-code-bg);
  color: var(--cgpt-text-secondary);
  font-family: var(--cgpt-font-mono);
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 260px;
  overflow-y: auto;
}
.xj-gb-chal-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
}
.xj-gb-chal-table th,
.xj-gb-chal-table td {
  padding: 7px 8px;
  border-bottom: 1px solid var(--cgpt-table-divider);
  text-align: left;
}
.xj-gb-chal-table th {
  color: var(--cgpt-text-tertiary);
  font-weight: 500;
  font-size: 11.5px;
}
.xj-gb-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 9999px;
  font-size: 11.5px;
  font-weight: 500;
  white-space: nowrap;
}
.xj-gb-tag.is-success {
  background: var(--cgpt-status-success-soft);
  color: var(--cgpt-accent-brand);
}
.xj-gb-tag.is-warn {
  background: var(--cgpt-status-warn-soft);
  color: var(--cgpt-status-warn);
}
.xj-gb-tag.is-neutral {
  background: var(--cgpt-bg-composer);
  color: var(--cgpt-text-secondary);
}
.xj-gb-tag.is-info {
  background: var(--cgpt-status-info-soft);
  color: var(--cgpt-tool-pill-fg);
}
`;

function ensureGradebookStyles(): void {
  if (typeof document === 'undefined') return;
  if (document.getElementById('xj-gradebook-styles')) return;
  const style = document.createElement('style');
  style.id = 'xj-gradebook-styles';
  style.textContent = GRADEBOOK_STYLES;
  document.head.appendChild(style);
}

function formatScore(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '';
  const num = Number(value);
  return Number.isInteger(num) ? String(num) : num.toFixed(1).replace(/\.0$/, '');
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const parsed = Date.parse(iso);
  if (!Number.isFinite(parsed)) return String(iso);
  const d = new Date(parsed);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getMonth() + 1}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function challengeStatusLabel(status: string, solved: boolean): { text: string; tone: 'success' | 'info' | 'neutral' } {
  if (solved || status === 'SOLVED' || status === 'COMPLETED') {
    return { text: '已解出', tone: 'success' };
  }
  if (status === 'IN_PROGRESS' || status === 'ATTEMPTED' || status === 'SUBMITTED') {
    return { text: '尝试中', tone: 'info' };
  }
  return { text: '未开始', tone: 'neutral' };
}

function unwrapPayload<T = any>(raw: any): T {
  if (raw && typeof raw === 'object' && raw.data && typeof raw.data === 'object' && !Array.isArray(raw.data)) {
    return raw.data as T;
  }
  return raw as T;
}

function normalizeColumnGroups(rawColumns: GradeColumn[], rawGroups?: GradeColumnGroup[]): GradeColumnGroup[] {
  if (Array.isArray(rawGroups) && rawGroups.length > 0) {
    return rawGroups.map((group) => ({
      groupKey: String(group.groupKey || ''),
      groupTitle: String(group.groupTitle || group.groupKey || ''),
      publishedToStudents: Boolean(group.publishedToStudents),
      partiallyPublished: Boolean(group.partiallyPublished),
      columnIds: Array.isArray(group.columnIds)
        ? group.columnIds.map(String)
        : (group.columns || []).map((c) => String(c.id)),
      columns: Array.isArray(group.columns) ? group.columns : [],
    }));
  }
  const byKey = new Map<string, GradeColumnGroup>();
  for (const col of rawColumns) {
    const gKey = col.groupKey || col.id;
    let group = byKey.get(gKey);
    if (!group) {
      group = {
        groupKey: gKey,
        groupTitle: col.groupTitle || col.title,
        publishedToStudents: false,
        partiallyPublished: false,
        columnIds: [],
        columns: [],
      };
      byKey.set(gKey, group);
    }
    group.columnIds.push(col.id);
    group.columns.push(col);
  }
  for (const group of byKey.values()) {
    const pubCount = group.columns.filter((c) => c.publishedToStudents).length;
    group.publishedToStudents = group.columns.length > 0 && pubCount === group.columns.length;
    group.partiallyPublished = pubCount > 0 && pubCount < group.columns.length;
  }
  return Array.from(byKey.values());
}

function normalizeGradebook(raw: any): GradebookPayload {
  const payload = unwrapPayload<any>(raw) || {};
  const columns: GradeColumn[] = Array.isArray(payload.columns) ? payload.columns : [];
  const columnGroups = normalizeColumnGroups(columns, payload.columnGroups);
  const students: StudentGradeRow[] = Array.isArray(payload.students) ? payload.students : [];
  const stats: GradebookStats = {
    studentCount: Number(payload.stats?.studentCount ?? students.length),
    inRosterCount: Number(payload.stats?.inRosterCount ?? students.filter((s) => !s.isOrphan).length),
    orphanCount: Number(payload.stats?.orphanCount ?? students.filter((s) => s.isOrphan).length),
    columnCount: Number(payload.stats?.columnCount ?? columns.length),
    groupCount: Number(payload.stats?.groupCount ?? columnGroups.length),
    publishedColumnCount: Number(
      payload.stats?.publishedColumnCount ?? columns.filter((c) => c.publishedToStudents).length,
    ),
    missingStudentCount: Number(
      payload.stats?.missingStudentCount ?? students.filter((s) => s.hasMissing).length,
    ),
    attentionStudentCount: Number(
      payload.stats?.attentionStudentCount ?? students.filter((s) => s.hasAttention).length,
    ),
    unconfirmedStudentCount: Number(
      payload.stats?.unconfirmedStudentCount ?? students.filter((s) => s.hasUnconfirmed).length,
    ),
    avgPlatformSolved: Number(payload.stats?.avgPlatformSolved ?? 0),
    totalChallenges: Number(payload.stats?.totalChallenges ?? 0),
  };
  return {
    dojo: {
      dojoId: Number(payload.dojo?.dojoId ?? 0),
      referenceId: String(payload.dojo?.referenceId || ''),
      name: String(payload.dojo?.name || payload.dojo?.referenceId || ''),
    },
    columns,
    columnGroups,
    students,
    stats,
    gradebookTemplate: payload.gradebookTemplate || null,
  };
}

interface DrawerAssignmentCardProps {
  assignment: StudentDrawerAssignment;
  saving: boolean;
  onSave: (updates: Array<{ entryId?: string | null; columnId: string; score: number | null; comment: string; status: string }>) => Promise<void>;
}

function DrawerAssignmentCard({ assignment, saving, onSave }: DrawerAssignmentCardProps) {
  const initialScores = useMemo(() => {
    const map: Record<string, string> = {};
    for (const col of assignment.columns) {
      map[col.columnId] = formatScore(col.score);
    }
    return map;
  }, [assignment]);

  const initialComment = useMemo(() => {
    const texts = assignment.columns
      .map((c) => (c.comment || '').trim())
      .filter((t, i, arr) => Boolean(t) && arr.indexOf(t) === i);
    return texts.join('\n');
  }, [assignment]);

  const [scoreDrafts, setScoreDrafts] = useState<Record<string, string>>(initialScores);
  const [commentDraft, setCommentDraft] = useState<string>(initialComment);
  const [expandedFile, setExpandedFile] = useState<string | null>(null);

  useEffect(() => {
    setScoreDrafts(initialScores);
    setCommentDraft(initialComment);
  }, [initialScores, initialComment]);

  const isDirty = useMemo(() => {
    if (commentDraft.trim() !== initialComment.trim()) return true;
    for (const col of assignment.columns) {
      if ((scoreDrafts[col.columnId] ?? '') !== (initialScores[col.columnId] ?? '')) return true;
    }
    return false;
  }, [assignment.columns, commentDraft, initialComment, initialScores, scoreDrafts]);

  const attentionNotes = useMemo(() => {
    const seen = new Set<string>();
    const list: string[] = [];
    for (const col of assignment.columns) {
      const note = (col.attentionNote || '').trim();
      if (note && !seen.has(note)) {
        seen.add(note);
        list.push(note);
      }
    }
    return list;
  }, [assignment.columns]);

  const files = useMemo(() => {
    const byName = new Map<string, SubmissionFilePreview>();
    for (const col of assignment.columns) {
      for (const f of col.submissionFiles || []) {
        if (!f || !f.name) continue;
        if (!byName.has(f.name) || (f.excerpt && !byName.get(f.name)?.excerpt)) {
          byName.set(f.name, f);
        }
      }
    }
    return Array.from(byName.values());
  }, [assignment.columns]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const updates = assignment.columns.map((col, idx) => {
      const raw = (scoreDrafts[col.columnId] ?? '').trim();
      const parsed = raw === '' ? null : Number(raw);
      const validScore = parsed !== null && Number.isFinite(parsed) ? parsed : null;
      return {
        entryId: col.entryId,
        columnId: col.columnId,
        score: validScore,
        comment: idx === 0 ? commentDraft.trim() : col.comment || commentDraft.trim(),
        status: validScore === null ? 'MISSING' : 'CONFIRMED',
      };
    });
    await onSave(updates);
  };

  return (
    <form className="xj-gb-assign-card" onSubmit={handleSubmit}>
      <div className="xj-gb-assign-card-head">
        <strong>{assignment.groupTitle}</strong>
        <span className={`xj-gb-tag ${assignment.publishedToStudents ? 'is-success' : 'is-neutral'}`}>
          {assignment.publishedToStudents ? '已向学生公布' : '未公布'}
        </span>
      </div>

      {attentionNotes.length > 0 && (
        <div className="xj-gb-attention-banner" role="note">
          <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 2 }} />
          <div>{attentionNotes.join('；')}</div>
        </div>
      )}

      <div className="xj-gb-edit-grid">
        {assignment.columns.map((col) => {
          const inputId = `gb-drawer-score-${col.columnId}`;
          const labelText = assignment.columns.length > 1 ? col.title : '成绩';
          return (
            <div className="xj-gb-score-field" key={col.columnId}>
              <label htmlFor={inputId}>
                {labelText}
                {col.maxScore ? ` (${col.minScore ?? 0}–${col.maxScore})` : ''}
              </label>
              <input
                id={inputId}
                type="number"
                step="0.5"
                min={0}
                max={col.maxScore || 100}
                placeholder="未交"
                value={scoreDrafts[col.columnId] ?? ''}
                onChange={(ev) =>
                  setScoreDrafts((prev) => ({ ...prev, [col.columnId]: ev.target.value }))
                }
              />
            </div>
          );
        })}
      </div>

      <div className="xj-gb-comment-field">
        <label htmlFor={`gb-drawer-comment-${assignment.groupKey}`}>教师评语与给分依据</label>
        <textarea
          id={`gb-drawer-comment-${assignment.groupKey}`}
          placeholder="填写直白的给分理由或反馈，向学生公布后学生本人可见"
          value={commentDraft}
          onChange={(ev) => setCommentDraft(ev.target.value)}
        />
      </div>

      {files.length > 0 && (
        <div className="xj-gb-file-list">
          {files.map((file) => {
            const isOpen = expandedFile === file.name;
            const metaParts: string[] = [];
            if (typeof file.words === 'number' && file.words > 0) metaParts.push(`${file.words} 字`);
            if (typeof file.images === 'number' && file.images > 0) metaParts.push(`${file.images} 图`);
            return (
              <div className="xj-gb-file-item" key={file.name}>
                <button
                  type="button"
                  className="xj-gb-file-btn"
                  aria-expanded={isOpen}
                  onClick={() => setExpandedFile(isOpen ? null : file.name)}
                >
                  <span className="xj-gb-popover-item-main">
                    <FileText size={14} style={{ color: 'var(--cgpt-text-secondary)', flexShrink: 0 }} />
                    <span>{file.name}</span>
                  </span>
                  <span className="xj-gb-popover-item-main" style={{ gap: 6 }}>
                    {metaParts.length > 0 && (
                      <span className="xj-gb-popover-item-sub">{metaParts.join(' · ')}</span>
                    )}
                    <ChevronRight
                      size={14}
                      style={{
                        color: 'var(--cgpt-text-tertiary)',
                        transform: isOpen ? 'rotate(90deg)' : 'none',
                        transition: 'transform 140ms ease',
                      }}
                    />
                  </span>
                </button>
                {isOpen && (
                  <pre className="xj-gb-file-excerpt">
                    {file.excerpt && file.excerpt.trim()
                      ? file.excerpt
                      : '该文件暂未提取正文摘要。'}
                  </pre>
                )}
              </div>
            );
          })}
        </div>
      )}

      {isDirty && (
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button
            type="button"
            className="xj-btn xj-btn-ghost xj-btn-sm"
            disabled={saving}
            onClick={() => {
              setScoreDrafts(initialScores);
              setCommentDraft(initialComment);
            }}
          >
            还原
          </button>
          <button type="submit" className="xj-btn xj-btn-primary xj-btn-sm" disabled={saving}>
            {saving ? <Loader2 size={14} className="xj-spinner" /> : <Check size={14} />}
            <span>保存修改</span>
          </button>
        </div>
      )}
    </form>
  );
}

export function TeacherGradebookApp({
  mode = 'course',
  dojoRef: initialDojoRef = '',
}: TeacherGradebookAppProps) {
  useEffect(() => {
    ensureGradebookStyles();
  }, []);

  const isGlobal = mode === 'global';
  const [courses, setCourses] = useState<CourseSummary[]>([]);
  const [coursesLoading, setCoursesLoading] = useState<boolean>(isGlobal);
  const [selectedDojoRef, setSelectedDojoRef] = useState<string>(() => {
    if (initialDojoRef) return initialDojoRef;
    if (typeof window !== 'undefined') {
      return new URLSearchParams(window.location.search).get('dojo') || '';
    }
    return '';
  });

  const [gradebook, setGradebook] = useState<GradebookPayload | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string>('');

  const [searchQuery, setSearchQuery] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [viewMode, setViewMode] = useState<ViewMode>('summary');
  const [selectedGroupKey, setSelectedGroupKey] = useState<string>('');

  const [openPopover, setOpenPopover] = useState<OpenPopover>(null);
  const [publishBusyKey, setPublishBusyKey] = useState<string | null>(null);
  const [importingRoster, setImportingRoster] = useState<boolean>(false);

  const [editingCell, setEditingCell] = useState<{
    studentNumber: string;
    columnId: string;
    entryId: string | null;
    value: string;
    initialValue: string;
  } | null>(null);
  const [savingCellKey, setSavingCellKey] = useState<string | null>(null);

  const [drawerStudentNumber, setDrawerStudentNumber] = useState<string | null>(null);
  const [studentDetail, setStudentDetail] = useState<StudentDetailPayload | null>(null);
  const [drawerLoading, setDrawerLoading] = useState<boolean>(false);
  const [drawerSaving, setDrawerSaving] = useState<boolean>(false);

  const toolbarRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!isGlobal && initialDojoRef && initialDojoRef !== selectedDojoRef) {
      setSelectedDojoRef(initialDojoRef);
    }
  }, [initialDojoRef, isGlobal, selectedDojoRef]);

  const fetchCourses = useCallback(async () => {
    if (!isGlobal) return;
    setCoursesLoading(true);
    try {
      const res = await apiJson<any>('/pwncollege_api/v1/teaching/gradebook/courses');
      if (!res.ok || !res.data || res.data.success === false) {
        setErrorMsg((res.data as any)?.error || '无法读取授课课程列表。');
        setCourses([]);
        return;
      }
      const payload = unwrapPayload<any>(res.data);
      const list: CourseSummary[] = Array.isArray(payload.courses) ? payload.courses : [];
      setCourses(list);
      setSelectedDojoRef((prev) => {
        if (prev && list.some((c) => c.referenceId === prev || String(c.dojoId) === prev)) {
          return prev;
        }
        return list[0]?.referenceId || '';
      });
    } catch {
      setErrorMsg('无法读取授课课程列表，请稍后重试。');
    } finally {
      setCoursesLoading(false);
    }
  }, [isGlobal]);

  useEffect(() => {
    void fetchCourses();
  }, [fetchCourses]);

  const fetchGradebook = useCallback(async (dojoRef: string, silent = false) => {
    if (!dojoRef) {
      setGradebook(null);
      return;
    }
    if (!silent) {
      setLoading(true);
      setErrorMsg('');
    }
    try {
      const res = await apiJson<any>(
        `/pwncollege_api/v1/teaching/gradebook?dojo=${encodeURIComponent(dojoRef)}`,
      );
      if (!res.ok || !res.data || res.data.success === false) {
        setErrorMsg((res.data as any)?.error || '无法加载课程成绩单。');
        if (!silent) setGradebook(null);
        return;
      }
      const normalized = normalizeGradebook(res.data);
      setGradebook(normalized);
      setSelectedGroupKey((prev) => {
        if (prev && normalized.columnGroups.some((g) => g.groupKey === prev)) return prev;
        return normalized.columnGroups[0]?.groupKey || '';
      });
    } catch {
      setErrorMsg('无法加载课程成绩单，请稍后重试。');
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!selectedDojoRef) return;
    void fetchGradebook(selectedDojoRef);
  }, [selectedDojoRef, fetchGradebook]);

  const fetchStudentDetail = useCallback(
    async (studentNumber: string) => {
      const targetDojo = gradebook?.dojo.referenceId || selectedDojoRef;
      if (!targetDojo || !studentNumber) return;
      setDrawerLoading(true);
      try {
        const res = await apiJson<any>(
          `/pwncollege_api/v1/teaching/gradebook/students/${encodeURIComponent(studentNumber)}?dojo=${encodeURIComponent(targetDojo)}`,
        );
        if (!res.ok || !res.data || res.data.success === false) {
          toastQueue.push((res.data as any)?.error || '无法读取学生详情。', { variant: 'error' });
          return;
        }
        const payload = unwrapPayload<StudentDetailPayload>(res.data);
        setStudentDetail(payload);
      } catch {
        toastQueue.push('无法读取学生详情，请稍后重试。', { variant: 'error' });
      } finally {
        setDrawerLoading(false);
      }
    },
    [gradebook?.dojo.referenceId, selectedDojoRef],
  );

  useEffect(() => {
    if (!drawerStudentNumber) {
      setStudentDetail(null);
      return;
    }
    void fetchStudentDetail(drawerStudentNumber);
  }, [drawerStudentNumber, fetchStudentDetail]);

  useEffect(() => {
    if (!openPopover) return;
    const onPointerDown = (ev: MouseEvent) => {
      if (toolbarRef.current && !toolbarRef.current.contains(ev.target as Node)) {
        setOpenPopover(null);
      }
    };
    const popEsc = escStack.push('gradebook-popover', ESCAPE_LEVEL.POPOVER_OR_MENU, () => {
      setOpenPopover(null);
      return true;
    });
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') {
        ev.stopPropagation();
        setOpenPopover(null);
      }
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      popEsc();
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [openPopover]);

  useEffect(() => {
    if (!drawerStudentNumber) return;
    const popEsc = escStack.push('gradebook-student-drawer', ESCAPE_LEVEL.MODAL_OR_DRAWER, () => {
      setDrawerStudentNumber(null);
      return true;
    });
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') {
        setDrawerStudentNumber(null);
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => {
      popEsc();
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [drawerStudentNumber]);

  const activeDojoRef = gradebook?.dojo.referenceId || selectedDojoRef;
  const activeCourse = useMemo(
    () => courses.find((c) => c.referenceId === activeDojoRef) || null,
    [courses, activeDojoRef],
  );

  const handleSelectCourse = (ref: string) => {
    setOpenPopover(null);
    setDrawerStudentNumber(null);
    setEditingCell(null);
    setSelectedDojoRef(ref);
    if (isGlobal && typeof window !== 'undefined') {
      const next = new URL(window.location.href);
      next.searchParams.set('dojo', ref);
      window.history.replaceState(null, '', next.toString());
    }
  };

  const commitCellEdit = useCallback(async () => {
    if (!editingCell || !activeDojoRef) return;
    const { studentNumber, columnId, entryId, value, initialValue } = editingCell;
    const trimmed = value.trim();
    if (trimmed === initialValue.trim()) {
      setEditingCell(null);
      return;
    }
    const parsed = trimmed === '' ? null : Number(trimmed);
    if (trimmed !== '' && !Number.isFinite(parsed)) {
      toastQueue.push('请输入有效数字分数。', { variant: 'error' });
      return;
    }
    const cellKey = `${studentNumber}:${columnId}`;
    setSavingCellKey(cellKey);
    setEditingCell(null);
    try {
      const res = await apiJson<any>('/pwncollege_api/v1/teaching/gradebook/entries', {
        method: 'PATCH',
        body: {
          dojo: activeDojoRef,
          entryId: entryId || undefined,
          columnId,
          studentNumber,
          score: parsed,
          status: parsed === null ? 'MISSING' : 'CONFIRMED',
        },
      });
      if (!res.ok || !res.data || res.data.success === false) {
        toastQueue.push((res.data as any)?.error || '保存分数失败。', { variant: 'error' });
        return;
      }
      toastQueue.push('分数已保存。', { variant: 'success' });
      await fetchGradebook(activeDojoRef, true);
      if (drawerStudentNumber === studentNumber) {
        await fetchStudentDetail(studentNumber);
      }
    } catch {
      toastQueue.push('保存分数失败，请稍后重试。', { variant: 'error' });
    } finally {
      setSavingCellKey(null);
    }
  }, [activeDojoRef, drawerStudentNumber, editingCell, fetchGradebook, fetchStudentDetail]);

  const handlePublishToggle = useCallback(
    async (opts: { groupKey?: string; all?: boolean; published: boolean }) => {
      if (!activeDojoRef) return;
      const busyId = opts.all ? (opts.published ? '__all_on' : '__all_off') : opts.groupKey || '__pub';
      setPublishBusyKey(busyId);
      try {
        const body: Record<string, any> = {
          dojo: activeDojoRef,
          published: opts.published,
        };
        if (opts.all) {
          body.all = true;
        } else if (opts.groupKey) {
          body.groupKeys = [opts.groupKey];
        }
        const res = await apiJson<any>('/pwncollege_api/v1/teaching/gradebook/publish', {
          method: 'POST',
          body,
        });
        if (!res.ok || !res.data || res.data.success === false) {
          toastQueue.push((res.data as any)?.error || '更新公布状态失败。', { variant: 'error' });
          return;
        }
        toastQueue.push(
          opts.published ? '已向学生公布所选成绩。' : '已撤回所选成绩的学生可见权限。',
          { variant: 'success' },
        );
        await fetchGradebook(activeDojoRef, true);
        if (isGlobal) void fetchCourses();
        if (drawerStudentNumber) void fetchStudentDetail(drawerStudentNumber);
      } catch {
        toastQueue.push('更新公布状态失败，请稍后重试。', { variant: 'error' });
      } finally {
        setPublishBusyKey(null);
      }
    },
    [activeDojoRef, drawerStudentNumber, fetchCourses, fetchGradebook, fetchStudentDetail, isGlobal],
  );

  const handleRosterFileChange = useCallback(
    async (ev: React.ChangeEvent<HTMLInputElement>) => {
      const file = ev.target.files?.[0];
      ev.target.value = '';
      if (!file || !activeDojoRef) return;
      setOpenPopover(null);
      setImportingRoster(true);
      try {
        const form = new FormData();
        form.append('file', file);
        form.append('dojo', activeDojoRef);
        const headers: Record<string, string> = { Accept: 'application/json' };
        const nonce = getCsrfNonce();
        if (nonce) headers['CSRF-Token'] = nonce;
        if (isPreviewStudentActive()) headers['X-XJ-Preview'] = 'student';
        const resp = await fetch('/pwncollege_api/v1/teaching/gradebook/import-roster', {
          method: 'POST',
          headers,
          body: form,
          credentials: 'same-origin',
        });
        const data = await resp.json().catch(() => null);
        if (!resp.ok || !data || data.success === false) {
          toastQueue.push(data?.error || '导入名单失败，请检查文件格式。', { variant: 'error' });
          return;
        }
        const count = Number(data.studentCount ?? 0);
        const matched = Number(data.matchedPlatformCount ?? 0);
        toastQueue.push(`已导入 ${count} 名学生（匹配平台账号 ${matched} 人）。`, { variant: 'success' });
        await fetchGradebook(activeDojoRef);
        if (isGlobal) void fetchCourses();
      } catch {
        toastQueue.push('导入名单失败，请稍后重试。', { variant: 'error' });
      } finally {
        setImportingRoster(false);
      }
    },
    [activeDojoRef, fetchCourses, fetchGradebook, isGlobal],
  );

  const handleDrawerAssignmentSave = useCallback(
    async (
      updates: Array<{
        entryId?: string | null;
        columnId: string;
        score: number | null;
        comment: string;
        status: string;
      }>,
    ) => {
      if (!activeDojoRef || !drawerStudentNumber) return;
      setDrawerSaving(true);
      try {
        const res = await apiJson<any>('/pwncollege_api/v1/teaching/gradebook/entries', {
          method: 'PATCH',
          body: {
            dojo: activeDojoRef,
            updates: updates.map((u) => ({
              entryId: u.entryId || undefined,
              columnId: u.columnId,
              studentNumber: drawerStudentNumber,
              score: u.score,
              comment: u.comment,
              status: u.status,
            })),
          },
        });
        if (!res.ok || !res.data || res.data.success === false) {
          toastQueue.push((res.data as any)?.error || '保存修改失败。', { variant: 'error' });
          return;
        }
        toastQueue.push('已保存学生成绩与评语。', { variant: 'success' });
        await Promise.all([
          fetchGradebook(activeDojoRef, true),
          fetchStudentDetail(drawerStudentNumber),
        ]);
      } catch {
        toastQueue.push('保存修改失败，请稍后重试。', { variant: 'error' });
      } finally {
        setDrawerSaving(false);
      }
    },
    [activeDojoRef, drawerStudentNumber, fetchGradebook, fetchStudentDetail],
  );

  const filteredStudents = useMemo(() => {
    const list = gradebook?.students || [];
    const q = searchQuery.trim().toLowerCase();
    return list.filter((student) => {
      if (q) {
        const hit =
          student.studentNumber.toLowerCase().includes(q) ||
          student.studentName.toLowerCase().includes(q) ||
          (student.username || '').toLowerCase().includes(q);
        if (!hit) return false;
      }
      if (statusFilter === 'missing') return student.hasMissing;
      if (statusFilter === 'attention') return student.hasAttention;
      if (statusFilter === 'unconfirmed') return student.hasUnconfirmed;
      return true;
    });
  }, [gradebook?.students, searchQuery, statusFilter]);

  const activeGroup = useMemo(() => {
    const groups = gradebook?.columnGroups || [];
    if (!groups.length) return null;
    return groups.find((g) => g.groupKey === selectedGroupKey) || groups[0];
  }, [gradebook?.columnGroups, selectedGroupKey]);

  const hasSubColumns = useMemo(
    () => (gradebook?.columnGroups || []).some((g) => g.columns.length > 1),
    [gradebook?.columnGroups],
  );

  const exportUrl = useCallback(
    (format: 'xls' | 'xlsx' | 'csv') =>
      `/pwncollege_api/v1/teaching/gradebook/export?dojo=${encodeURIComponent(activeDojoRef)}&format=${format}`,
    [activeDojoRef],
  );

  const cocreateHref = useMemo(() => {
    const qs = new URLSearchParams();
    if (activeDojoRef) qs.set('dojo', activeDojoRef);
    qs.set('intent', 'grading');
    return `/teacher?${qs.toString()}`;
  }, [activeDojoRef]);

  const renderScoreCell = (student: StudentGradeRow, col: GradeColumn) => {
    const entry = student.entries?.[col.id];
    const scoreVal = entry ? entry.score : (student.scores?.[col.id] ?? null);
    const cellKey = `${student.studentNumber}:${col.id}`;
    const isEditing =
      editingCell?.studentNumber === student.studentNumber && editingCell?.columnId === col.id;
    const isSaving = savingCellKey === cellKey;
    const isMissing = scoreVal === null || scoreVal === undefined || entry?.status === 'MISSING';
    const isDraft = !isMissing && entry?.status === 'DRAFT';
    const hasAttention = Boolean(entry?.attentionFlag || entry?.attentionNote);

    return (
      <td className="xj-gb-score-td" key={col.id}>
        {isEditing ? (
          <input
            className="xj-gb-score-input"
            type="number"
            step="0.5"
            min={0}
            max={col.maxScore || 100}
            autoFocus
            aria-label={`编辑 ${student.studentName} ${col.title} 成绩`}
            value={editingCell.value}
            onChange={(ev) =>
              setEditingCell((prev) => (prev ? { ...prev, value: ev.target.value } : null))
            }
            onBlur={() => void commitCellEdit()}
            onKeyDown={(ev) => {
              if (ev.key === 'Enter') {
                ev.preventDefault();
                void commitCellEdit();
              } else if (ev.key === 'Escape') {
                ev.preventDefault();
                ev.stopPropagation();
                setEditingCell(null);
              }
            }}
          />
        ) : (
          <button
            type="button"
            className="xj-gb-score-btn"
            disabled={isSaving}
            title={
              hasAttention
                ? entry?.attentionNote || '需关注，点击修改分数'
                : '点击修改分数'
            }
            onClick={() => {
              const strVal = formatScore(scoreVal);
              setEditingCell({
                studentNumber: student.studentNumber,
                columnId: col.id,
                entryId: entry?.id || null,
                value: strVal,
                initialValue: strVal,
              });
            }}
          >
            {isSaving ? (
              <Loader2 size={13} className="xj-spinner" />
            ) : isMissing ? (
              <span className="xj-gb-badge-missing">未交</span>
            ) : (
              <>
                <span>{formatScore(scoreVal)}</span>
                {isDraft && <span className="xj-gb-badge-draft">待确认</span>}
              </>
            )}
            {hasAttention && (
              <span className="xj-gb-badge-warn" aria-label="需关注">
                <AlertTriangle size={13} />
              </span>
            )}
          </button>
        )}
      </td>
    );
  };

  const renderPlatformCell = (student: StudentGradeRow) => {
    const prog = student.platformProgress;
    if (!prog || !prog.linked) {
      return (
        <td className="xj-gb-progress-cell is-left">
          <span className="xj-gb-progress-unlinked">未关联账号</span>
        </td>
      );
    }
    const pct = prog.total > 0 ? Math.min(100, Math.round((prog.solved / prog.total) * 100)) : 0;
    return (
      <td className="xj-gb-progress-cell is-left">
        <div className="xj-gb-progress-wrap">
          <span className="xj-gb-progress-bar" aria-hidden="true">
            <i style={{ width: `${pct}%` }} />
          </span>
          <span className="xj-gb-progress-label">
            {prog.total > 0 ? `${prog.solved} / ${prog.total} 题` : prog.label || '已关联'}
          </span>
        </div>
      </td>
    );
  };

  const publishedColCount = gradebook?.stats.publishedColumnCount ?? 0;

  return (
    <div className="xj-gb-root" data-testid="teacher-gradebook-app">
      <input
        ref={fileInputRef}
        type="file"
        accept=".xls,.xlsx,.csv"
        hidden
        onChange={handleRosterFileChange}
      />

      <div className="xj-gb-toolbar" ref={toolbarRef}>
        <div className="xj-gb-toolbar-left">
          {isGlobal && (
            <div className="xj-gb-popover-wrap">
              <button
                type="button"
                className="xj-btn xj-btn-secondary xj-btn-sm"
                aria-haspopup="menu"
                aria-expanded={openPopover === 'course'}
                onClick={() => setOpenPopover(openPopover === 'course' ? null : 'course')}
              >
                <BookOpen size={14} />
                <span>{gradebook?.dojo.name || activeCourse?.name || '选择课程'}</span>
                <ChevronDown size={14} />
              </button>
              {openPopover === 'course' && (
                <div className="xj-gb-popover" role="menu" aria-label="切换课程">
                  <div className="xj-gb-popover-head">授课课程</div>
                  {courses.length === 0 ? (
                    <div className="xj-gb-popover-head">暂无课程</div>
                  ) : (
                    courses.map((course) => {
                      const isCurrent = course.referenceId === activeDojoRef;
                      return (
                        <button
                          key={course.referenceId}
                          type="button"
                          role="menuitemradio"
                          aria-checked={isCurrent}
                          className={`xj-gb-popover-item${isCurrent ? ' is-active' : ''}`}
                          onClick={() => handleSelectCourse(course.referenceId)}
                        >
                          <span className="xj-gb-popover-item-main">
                            {isCurrent ? (
                              <Check size={14} style={{ color: 'var(--cgpt-accent-brand)' }} />
                            ) : (
                              <span style={{ width: 14, display: 'inline-block' }} />
                            )}
                            <span>{course.name}</span>
                          </span>
                          <span className="xj-gb-popover-item-sub">
                            {course.studentCount} 人 · {course.columnCount} 项
                          </span>
                        </button>
                      );
                    })
                  )}
                </div>
              )}
            </div>
          )}

          <label className="xj-gb-search">
            <Search size={14} style={{ color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }} />
            <input
              type="search"
              placeholder="搜索学号或姓名"
              aria-label="搜索学号或姓名"
              value={searchQuery}
              onChange={(ev) => setSearchQuery(ev.target.value)}
            />
            {searchQuery && (
              <button
                type="button"
                className="xj-gb-search-clear"
                aria-label="清除搜索"
                onClick={() => setSearchQuery('')}
              >
                <X size={13} />
              </button>
            )}
          </label>

          <div className="xj-gb-seg" role="radiogroup" aria-label="成绩表视图">
            <button
              type="button"
              role="radio"
              aria-checked={viewMode === 'summary'}
              className={`xj-gb-seg-btn${viewMode === 'summary' ? ' is-active' : ''}`}
              onClick={() => setViewMode('summary')}
            >
              按学生汇总
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={viewMode === 'assignment'}
              className={`xj-gb-seg-btn${viewMode === 'assignment' ? ' is-active' : ''}`}
              onClick={() => setViewMode('assignment')}
            >
              按单次作业
            </button>
          </div>

          {viewMode === 'assignment' && (gradebook?.columnGroups.length ?? 0) > 0 && (
            <div className="xj-gb-popover-wrap">
              <button
                type="button"
                className="xj-btn xj-btn-secondary xj-btn-sm"
                aria-haspopup="menu"
                aria-expanded={openPopover === 'assignment'}
                onClick={() => setOpenPopover(openPopover === 'assignment' ? null : 'assignment')}
              >
                <Table2 size={14} />
                <span>{activeGroup?.groupTitle || '选择作业'}</span>
                <ChevronDown size={14} />
              </button>
              {openPopover === 'assignment' && (
                <div className="xj-gb-popover" role="menu" aria-label="选择单次作业">
                  <div className="xj-gb-popover-head">选择作业</div>
                  {(gradebook?.columnGroups || []).map((g) => {
                    const isCurrent = g.groupKey === activeGroup?.groupKey;
                    return (
                      <button
                        key={g.groupKey}
                        type="button"
                        role="menuitemradio"
                        aria-checked={isCurrent}
                        className={`xj-gb-popover-item${isCurrent ? ' is-active' : ''}`}
                        onClick={() => {
                          setSelectedGroupKey(g.groupKey);
                          setOpenPopover(null);
                        }}
                      >
                        <span className="xj-gb-popover-item-main">
                          <span
                            className={`xj-gb-pub-dot ${
                              g.publishedToStudents
                                ? 'is-published'
                                : g.partiallyPublished
                                  ? 'is-partial'
                                  : 'is-unpublished'
                            }`}
                          />
                          <span>{g.groupTitle}</span>
                        </span>
                        <span className="xj-gb-popover-item-sub">
                          {g.publishedToStudents ? '已公布' : '未公布'}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>

        <div className="xj-gb-toolbar-right">
          <div className="xj-gb-popover-wrap">
            <button
              type="button"
              className="xj-btn xj-btn-secondary xj-btn-sm"
              data-testid="gradebook-publish-btn"
              aria-haspopup="menu"
              aria-expanded={openPopover === 'publish'}
              disabled={!activeDojoRef || (gradebook?.columnGroups.length ?? 0) === 0}
              onClick={() => setOpenPopover(openPopover === 'publish' ? null : 'publish')}
            >
              <Globe size={14} />
              <span>向学生公布</span>
              {publishedColCount > 0 && (
                <span className="xj-gb-pub-dot is-published" aria-hidden="true" />
              )}
              <ChevronDown size={14} />
            </button>
            {openPopover === 'publish' && gradebook && (
              <div className="xj-gb-popover is-right" role="menu" aria-label="向学生公布管理">
                <div className="xj-gb-popover-head">
                  按作业控制学生端可见性（公布后仅学生本人可见）
                </div>
                {gradebook.columnGroups.map((group) => (
                  <div
                    key={group.groupKey}
                    className="xj-gb-popover-item"
                    style={{ cursor: 'default' }}
                  >
                    <span className="xj-gb-popover-item-main">
                      <span
                        className={`xj-gb-pub-dot ${
                          group.publishedToStudents
                            ? 'is-published'
                            : group.partiallyPublished
                              ? 'is-partial'
                              : 'is-unpublished'
                        }`}
                      />
                      <span>{group.groupTitle}</span>
                    </span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={group.publishedToStudents}
                      aria-label={`切换 ${group.groupTitle} 向学生公布状态`}
                      className="xj-gb-switch"
                      disabled={publishBusyKey !== null}
                      onClick={() =>
                        void handlePublishToggle({
                          groupKey: group.groupKey,
                          published: !group.publishedToStudents,
                        })
                      }
                    />
                  </div>
                ))}
                <div className="xj-gb-popover-footer">
                  <button
                    type="button"
                    className="xj-btn xj-btn-ghost xj-btn-sm"
                    disabled={publishBusyKey !== null}
                    onClick={() => void handlePublishToggle({ all: true, published: false })}
                  >
                    全部撤回
                  </button>
                  <button
                    type="button"
                    className="xj-btn xj-btn-primary xj-btn-sm"
                    disabled={publishBusyKey !== null}
                    onClick={() => void handlePublishToggle({ all: true, published: true })}
                  >
                    全部公布
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className="xj-gb-popover-wrap">
            <button
              type="button"
              className="xj-btn xj-btn-secondary xj-btn-sm"
              data-testid="gradebook-export-btn"
              aria-haspopup="menu"
              aria-expanded={openPopover === 'export'}
              disabled={!activeDojoRef || importingRoster}
              onClick={() => setOpenPopover(openPopover === 'export' ? null : 'export')}
            >
              {importingRoster ? <Loader2 size={14} className="xj-spinner" /> : <Download size={14} />}
              <span>导入 / 导出</span>
              <ChevronDown size={14} />
            </button>
            {openPopover === 'export' && (
              <div className="xj-gb-popover is-right" role="menu" aria-label="导入与导出">
                <button
                  type="button"
                  role="menuitem"
                  className="xj-gb-popover-item"
                  onClick={() => {
                    setOpenPopover(null);
                    fileInputRef.current?.click();
                  }}
                >
                  <span className="xj-gb-popover-item-main">
                    <Upload size={14} />
                    <span>导入名单 / 成绩模板</span>
                  </span>
                  <span className="xj-gb-popover-item-sub">.xls/.xlsx/.csv</span>
                </button>
                <div className="xj-gb-popover-divider" role="separator" />
                <a
                  role="menuitem"
                  className="xj-gb-popover-item"
                  href={exportUrl('xls')}
                  download
                  onClick={() => setOpenPopover(null)}
                >
                  <span className="xj-gb-popover-item-main">
                    <FileSpreadsheet size={14} />
                    <span>导出教务原格式 (.xls)</span>
                  </span>
                  {gradebook?.gradebookTemplate?.hasOriginalXls && (
                    <span className="xj-gb-popover-item-sub">原表回填</span>
                  )}
                </a>
                <a
                  role="menuitem"
                  className="xj-gb-popover-item"
                  href={exportUrl('xlsx')}
                  download
                  onClick={() => setOpenPopover(null)}
                >
                  <span className="xj-gb-popover-item-main">
                    <FileSpreadsheet size={14} />
                    <span>导出成绩明细 (.xlsx)</span>
                  </span>
                  <span className="xj-gb-popover-item-sub">多表汇总</span>
                </a>
                <a
                  role="menuitem"
                  className="xj-gb-popover-item"
                  href={exportUrl('csv')}
                  download
                  onClick={() => setOpenPopover(null)}
                >
                  <span className="xj-gb-popover-item-main">
                    <Download size={14} />
                    <span>导出 CSV (.csv)</span>
                  </span>
                  <span className="xj-gb-popover-item-sub">UTF-8</span>
                </a>
              </div>
            )}
          </div>

          <a
            href={cocreateHref}
            className="xj-btn xj-btn-primary xj-btn-sm"
            data-testid="gradebook-go-cocreate-btn"
          >
            <Sparkles size={14} />
            <span>去 AI 共创批改</span>
          </a>
        </div>
      </div>

      {gradebook && (
        <div className="xj-gb-stats-strip">
          <div className="xj-gb-pills" role="group" aria-label="按状态筛选">
            {(
              [
                { id: 'all', label: '全部', count: gradebook?.stats.studentCount ?? 0 },
                { id: 'missing', label: '有未交', count: gradebook?.stats.missingStudentCount ?? 0 },
                { id: 'attention', label: '需关注', count: gradebook?.stats.attentionStudentCount ?? 0 },
                { id: 'unconfirmed', label: '待确认', count: gradebook?.stats.unconfirmedStudentCount ?? 0 },
              ] as Array<{ id: StatusFilter; label: string; count: number }>
            ).map((pill) => (
              <button
                key={pill.id}
                type="button"
                className={`xj-gb-pill-btn${statusFilter === pill.id ? ' is-active' : ''}`}
                aria-pressed={statusFilter === pill.id}
                onClick={() => setStatusFilter(pill.id)}
              >
                <span>{pill.label}</span>
                <span className="xj-gb-pill-count">{pill.count}</span>
              </button>
            ))}
          </div>
          <div className="xj-gb-stats-items">
            <span>
              在册 <strong>{gradebook.stats.inRosterCount}</strong> 人
            </span>
            {gradebook.stats.orphanCount > 0 && (
              <>
                <span className="xj-gb-stats-dot">·</span>
                <span>
                  册外提交 <strong>{gradebook.stats.orphanCount}</strong> 人
                </span>
              </>
            )}
            <span className="xj-gb-stats-dot">·</span>
            <span>
              作业 <strong>{gradebook.stats.groupCount}</strong> 项
            </span>
            <span className="xj-gb-stats-dot">·</span>
            <span>
              已向学生公布 <strong>{gradebook.stats.publishedColumnCount}</strong> /{' '}
              {gradebook.stats.columnCount} 列
            </span>
            {gradebook.stats.totalChallenges > 0 && (
              <>
                <span className="xj-gb-stats-dot">·</span>
                <span>
                  平台均解出 <strong>{gradebook.stats.avgPlatformSolved.toFixed(1)}</strong> /{' '}
                  {gradebook.stats.totalChallenges} 题
                </span>
              </>
            )}
            {gradebook.gradebookTemplate?.filename && (
              <>
                <span className="xj-gb-stats-dot">·</span>
                <span>模板 {gradebook.gradebookTemplate.filename}</span>
              </>
            )}
          </div>
        </div>
      )}

      {coursesLoading || loading ? (
        <div className="xj-gb-empty" role="status">
          <Loader2 size={22} className="xj-spinner xj-gb-empty-icon" />
          <span>正在加载课程成绩单…</span>
        </div>
      ) : errorMsg ? (
        <div className="xj-gb-empty" role="alert">
          <AlertTriangle size={24} className="xj-gb-empty-icon" />
          <h3>{errorMsg}</h3>
          <div className="xj-gb-empty-actions">
            <button
              type="button"
              className="xj-btn xj-btn-secondary xj-btn-sm"
              onClick={() => {
                if (activeDojoRef) void fetchGradebook(activeDojoRef);
                else void fetchCourses();
              }}
            >
              <RefreshCw size={14} />
              <span>重新加载</span>
            </button>
          </div>
        </div>
      ) : isGlobal && courses.length === 0 ? (
        <div className="xj-gb-empty">
          <Users size={26} className="xj-gb-empty-icon" />
          <h3>还没有授课课程</h3>
          <div className="xj-gb-empty-actions">
            <a href="/teacher/courses/new" className="xj-btn xj-btn-primary xj-btn-sm">
              新建课程
            </a>
          </div>
        </div>
      ) : !gradebook || (gradebook.students.length === 0 && gradebook.columns.length === 0) ? (
        <div className="xj-gb-empty">
          <Table2 size={26} className="xj-gb-empty-icon" />
          <h3>本课程还没有成绩记录</h3>
          <div className="xj-gb-empty-actions">
            <button
              type="button"
              className="xj-btn xj-btn-secondary xj-btn-sm"
              onClick={() => fileInputRef.current?.click()}
            >
              <Upload size={14} />
              <span>导入名单 / 成绩模板</span>
            </button>
            <a href={cocreateHref} className="xj-btn xj-btn-primary xj-btn-sm">
              <Sparkles size={14} />
              <span>去 AI 共创批改</span>
            </a>
          </div>
        </div>
      ) : viewMode === 'assignment' && activeGroup ? (
        <div className="xj-gb-table-shell">
          <div className="xj-gb-table-scroll">
            <table className="xj-gb-table" data-testid="gradebook-table">
              <thead>
                <tr>
                  <th className="is-left is-sticky-col-1">学号</th>
                  <th className="is-left is-sticky-col-2">姓名</th>
                  <th className="is-left">平台做题进度</th>
                  {activeGroup.columns.map((col) => (
                    <th key={col.id}>
                      <span className="xj-gb-group-th-inner">
                        <span
                          className={`xj-gb-pub-dot ${
                            col.publishedToStudents ? 'is-published' : 'is-unpublished'
                          }`}
                          title={col.publishedToStudents ? '已向学生公布' : '未公布'}
                        />
                        <span>
                          {activeGroup.columns.length > 1 ? col.title : activeGroup.groupTitle}
                        </span>
                      </span>
                    </th>
                  ))}
                  <th className="is-left">评语摘要</th>
                  <th>提交文件</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {filteredStudents.length === 0 ? (
                  <tr>
                    <td
                      colSpan={6 + activeGroup.columns.length}
                      style={{ textAlign: 'center', padding: 32, color: 'var(--cgpt-text-tertiary)' }}
                    >
                      没有符合筛选条件的学生
                    </td>
                  </tr>
                ) : (
                  filteredStudents.map((student) => {
                    const groupEntries = activeGroup.columns
                      .map((c) => student.entries?.[c.id])
                      .filter(Boolean) as GradeEntry[];
                    const commentText = groupEntries
                      .map((e) => (e.comment || '').trim())
                      .find(Boolean) || '';
                    const fileNames = new Set<string>();
                    for (const e of groupEntries) {
                      for (const f of e.submissionFiles || []) {
                        if (f?.name) fileNames.add(f.name);
                      }
                    }
                    const anyMissing = activeGroup.columns.some(
                      (c) =>
                        student.scores?.[c.id] === null ||
                        student.scores?.[c.id] === undefined ||
                        student.entries?.[c.id]?.status === 'MISSING',
                    );
                    const anyAttention = groupEntries.some(
                      (e) => Boolean(e.attentionFlag || e.attentionNote),
                    );
                    const anyDraft = groupEntries.some((e) => e.status === 'DRAFT');

                    return (
                      <tr
                        key={student.studentNumber}
                        className={
                          drawerStudentNumber === student.studentNumber ? 'is-selected' : undefined
                        }
                      >
                        <td className="is-left is-sticky-col-1">
                          <span className="xj-gb-sid">
                            <span>{student.studentNumber}</span>
                            {student.isOrphan && (
                              <span className="xj-gb-orphan-mark" title="册外提交">
                                册外
                              </span>
                            )}
                          </span>
                        </td>
                        <td className="is-left is-sticky-col-2">
                          <button
                            type="button"
                            className="xj-gb-name-btn"
                            onClick={() => setDrawerStudentNumber(student.studentNumber)}
                          >
                            <span>{student.studentName}</span>
                          </button>
                        </td>
                        {renderPlatformCell(student)}
                        {activeGroup.columns.map((col) => renderScoreCell(student, col))}
                        <td className="is-left">
                          <div className="xj-gb-comment-preview" title={commentText}>
                            {commentText || '—'}
                          </div>
                        </td>
                        <td style={{ textAlign: 'center', color: 'var(--cgpt-text-secondary)' }}>
                          {fileNames.size > 0 ? `${fileNames.size} 个` : '—'}
                        </td>
                        <td style={{ textAlign: 'center' }}>
                          {anyAttention ? (
                            <span className="xj-gb-tag is-warn">
                              <AlertTriangle size={12} />
                              <span>需关注</span>
                            </span>
                          ) : anyMissing ? (
                            <span className="xj-gb-badge-missing">未交</span>
                          ) : anyDraft ? (
                            <span className="xj-gb-tag is-info">待确认</span>
                          ) : (
                            <span className="xj-gb-tag is-success">已确认</span>
                          )}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        <div className="xj-gb-table-shell">
          <div className="xj-gb-table-scroll">
            <table className="xj-gb-table" data-testid="gradebook-table">
              <thead>
                <tr>
                  <th rowSpan={hasSubColumns ? 2 : 1} className="is-left is-sticky-col-1">
                    学号
                  </th>
                  <th rowSpan={hasSubColumns ? 2 : 1} className="is-left is-sticky-col-2">
                    姓名
                  </th>
                  <th rowSpan={hasSubColumns ? 2 : 1} className="is-left">
                    平台做题进度
                  </th>
                  {gradebook.columnGroups.map((group) => (
                    <th
                      key={group.groupKey}
                      colSpan={group.columns.length}
                      rowSpan={hasSubColumns && group.columns.length === 1 ? 2 : 1}
                    >
                      <span className="xj-gb-group-th-inner">
                        <span
                          className={`xj-gb-pub-dot ${
                            group.publishedToStudents
                              ? 'is-published'
                              : group.partiallyPublished
                                ? 'is-partial'
                                : 'is-unpublished'
                          }`}
                          title={
                            group.publishedToStudents
                              ? '已向学生公布'
                              : group.partiallyPublished
                                ? '部分列已公布'
                                : '未公布'
                          }
                        />
                        <span>{group.groupTitle}</span>
                      </span>
                    </th>
                  ))}
                  <th rowSpan={hasSubColumns ? 2 : 1}>综合均分</th>
                </tr>
                {hasSubColumns && (
                  <tr className="is-sub-row">
                    {gradebook.columnGroups.flatMap((group) =>
                      group.columns.length > 1
                        ? group.columns.map((col) => <th key={col.id}>{col.title}</th>)
                        : [],
                    )}
                  </tr>
                )}
              </thead>
              <tbody>
                {filteredStudents.length === 0 ? (
                  <tr>
                    <td
                      colSpan={4 + gradebook.columns.length}
                      style={{ textAlign: 'center', padding: 32, color: 'var(--cgpt-text-tertiary)' }}
                    >
                      没有符合筛选条件的学生
                    </td>
                  </tr>
                ) : (
                  filteredStudents.map((student) => (
                    <tr
                      key={student.studentNumber}
                      className={
                        drawerStudentNumber === student.studentNumber ? 'is-selected' : undefined
                      }
                    >
                      <td className="is-left is-sticky-col-1">
                        <span className="xj-gb-sid">
                          <span>{student.studentNumber}</span>
                          {student.isOrphan && (
                            <span className="xj-gb-orphan-mark" title="册外提交">
                              册外
                            </span>
                          )}
                        </span>
                      </td>
                      <td className="is-left is-sticky-col-2">
                        <button
                          type="button"
                          className="xj-gb-name-btn"
                          onClick={() => setDrawerStudentNumber(student.studentNumber)}
                        >
                          <span>{student.studentName}</span>
                          {student.hasAttention && (
                            <AlertTriangle size={13} style={{ color: 'var(--cgpt-status-warn)' }} />
                          )}
                        </button>
                      </td>
                      {renderPlatformCell(student)}
                      {gradebook.columnGroups.flatMap((group) =>
                        group.columns.map((col) => renderScoreCell(student, col)),
                      )}
                      <td className="xj-gb-avg-cell">
                        {student.averageScore !== null && student.averageScore !== undefined
                          ? student.averageScore.toFixed(1)
                          : '—'}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {drawerStudentNumber &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            className="xj-gb-drawer-backdrop"
            onClick={(ev) => {
              if (ev.target === ev.currentTarget) setDrawerStudentNumber(null);
            }}
          >
          <aside
            className="xj-gb-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="学生作业与上机详情"
            data-testid="gradebook-student-drawer"
          >
            <header className="xj-gb-drawer-header">
              <div>
                <div className="xj-gb-drawer-title-row">
                  <h2>{studentDetail?.student.studentName || '学生作业与上机详情'}</h2>
                  <span className="xj-gb-sid">{drawerStudentNumber}</span>
                  {studentDetail && (
                    <span
                      className={`xj-gb-tag ${
                        studentDetail.student.isOrphan ? 'is-warn' : 'is-neutral'
                      }`}
                    >
                      {studentDetail.student.isOrphan ? '册外提交' : '在册'}
                    </span>
                  )}
                </div>
                {studentDetail && (
                  <div className="xj-gb-drawer-meta">
                    <span>
                      平台账号：
                      {studentDetail.student.username || '未关联'}
                    </span>
                    <span>
                      全部均分：
                      {studentDetail.student.averageScore != null
                        ? studentDetail.student.averageScore.toFixed(1)
                        : '—'}
                    </span>
                    {studentDetail.student.publishedAverageScore != null && (
                      <span>
                        已公布均分：{studentDetail.student.publishedAverageScore.toFixed(1)}
                      </span>
                    )}
                  </div>
                )}
              </div>
              <button
                type="button"
                className="xj-icon-btn xj-icon-btn-sm"
                aria-label="关闭详情"
                onClick={() => setDrawerStudentNumber(null)}
              >
                <X size={16} />
              </button>
            </header>

            <div className="xj-gb-drawer-body">
              {drawerLoading && !studentDetail ? (
                <div className="xj-gb-empty" style={{ border: 0 }}>
                  <Loader2 size={20} className="xj-spinner xj-gb-empty-icon" />
                  <span>正在读取学生作业与实训记录…</span>
                </div>
              ) : studentDetail ? (
                <>
                  <section className="xj-gb-drawer-section">
                    <div className="xj-gb-drawer-section-head">
                      <h3>各次作业成绩与评语</h3>
                      <span className="xj-gb-popover-item-sub">
                        共 {studentDetail.assignments.length} 项
                      </span>
                    </div>
                    {studentDetail.assignments.length === 0 ? (
                      <div className="xj-gb-popover-item-sub">暂无作业成绩记录。</div>
                    ) : (
                      studentDetail.assignments.map((assign) => (
                        <DrawerAssignmentCard
                          key={assign.groupKey}
                          assignment={assign}
                          saving={drawerSaving}
                          onSave={handleDrawerAssignmentSave}
                        />
                      ))
                    )}
                  </section>

                  <section className="xj-gb-drawer-section">
                    <div className="xj-gb-drawer-section-head">
                      <h3>平台实训题做题明细</h3>
                      <span className="xj-gb-popover-item-sub">
                        {studentDetail.platformChallenges.filter((c) => c.solved).length} /{' '}
                        {studentDetail.platformChallenges.length} 题已解出
                      </span>
                    </div>
                    {studentDetail.platformChallenges.length === 0 ? (
                      <div className="xj-gb-popover-item-sub">本课程暂无在线实训题。</div>
                    ) : (
                      <table className="xj-gb-chal-table">
                        <thead>
                          <tr>
                            <th>题目</th>
                            <th>章节</th>
                            <th>状态</th>
                            <th>提交</th>
                            <th>首次通关</th>
                          </tr>
                        </thead>
                        <tbody>
                          {studentDetail.platformChallenges.map((ch) => {
                            const st = challengeStatusLabel(ch.status, ch.solved);
                            const latestAssessment =
                              Array.isArray(ch.assessments) && ch.assessments.length > 0
                                ? ch.assessments[0]
                                : null;
                            const assessScore =
                              latestAssessment?.score ?? latestAssessment?.totalScore ?? null;
                            return (
                              <tr key={`${ch.challengeId}-${ch.id}`}>
                                <td>
                                  <div style={{ fontWeight: 500 }}>{ch.name || ch.id}</div>
                                  {assessScore != null && (
                                    <div className="xj-gb-popover-item-sub">
                                      代码评分：{formatScore(Number(assessScore))}
                                    </div>
                                  )}
                                </td>
                                <td style={{ color: 'var(--cgpt-text-secondary)' }}>
                                  {ch.moduleName || '—'}
                                </td>
                                <td>
                                  <span className={`xj-gb-tag is-${st.tone}`}>
                                    {st.tone === 'success' ? (
                                      <CheckCircle2 size={12} />
                                    ) : st.tone === 'info' ? (
                                      <Clock size={12} />
                                    ) : (
                                      <Circle size={11} />
                                    )}
                                    <span>{st.text}</span>
                                  </span>
                                </td>
                                <td>
                                  {ch.correctSubmissions + ch.incorrectSubmissions > 0
                                    ? `${ch.correctSubmissions} 过 / ${ch.incorrectSubmissions} 错`
                                    : '—'}
                                </td>
                                <td style={{ color: 'var(--cgpt-text-secondary)' }}>
                                  {formatDateTime(ch.firstSolvedAt)}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    )}
                  </section>
                </>
              ) : null}
            </div>
          </aside>
        </div>,
          document.body,
        )}
    </div>
  );
}
