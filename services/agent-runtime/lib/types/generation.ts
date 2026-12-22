/**
 * Generation Types - Two-Stage Content Generation System
 *
 * Stage 1: User requirements + documents → Scene Outlines (per-page)
 * Stage 2: Scene Outlines → Full Scenes (slide/quiz/interactive/pbl with actions)
 */

import type { ActionType } from './action';
import type { MediaGenerationRequest } from '@/lib/media/types';
import type { CoursewareSlideData } from '@/lib/courseware/schema';

// ==================== PDF Image Types ====================

/**
 * Image extracted from PDF with metadata
 */
export interface PdfImage {
  id: string; // e.g., "img_1", "img_2"
  src: string; // base64 data URL (empty when stored in IndexedDB)
  pageNumber: number; // Page number in PDF
  description?: string; // Optional description for AI context
  storageId?: string; // Reference to IndexedDB (session_xxx_img_1)
  width?: number; // Image width (px or normalized)
  height?: number; // Image height (px or normalized)
  originalId?: string; // ID assigned by the extractor before bundle-level normalization
  sourceDocumentId?: string; // DocumentBundle source ID
  sourceDocumentName?: string; // Original source filename for citation back to material
  sourceDocumentOrder?: number; // Upload order in the bundle
  visionPriority?: number; // Higher values are attached first when vision budget is limited
}

/**
 * Image mapping for post-processing: image_id → base64 URL
 */
export type ImageMapping = Record<string, string>;

export interface SelectedCourseMaterial {
  id: string;
  file: File;
  name: string;
  size: number;
  lastModified: number;
  type: string;
  order: number;
}

export interface SessionDocumentSource {
  id: string;
  name: string;
  size: number;
  lastModified?: number;
  mimeType?: string;
  order: number;
  storageKey: string;
  providerId?: string;
}

// ==================== Stage 1 Input ====================

export interface UploadedDocument {
  id: string;
  name: string; // Original filename
  type: 'pdf' | 'docx' | 'pptx' | 'txt' | 'md' | 'image' | 'other';
  size: number; // Bytes
  uploadedAt: Date;
  contentSummary?: string; // Placeholder for parsing
  extractedTopics?: string[]; // Placeholder for parsing
  pageCount?: number;
  storageRef?: string;
}

/**
 * Simplified user requirements for course generation
 * All details (topic, duration, style, etc.) should be included in the requirement text
 */
export interface UserRequirements {
  requirement: string; // Single free-form text for all user input
  userNickname?: string; // Student nickname for personalization
  userBio?: string; // Student background for personalization
  webSearch?: boolean; // Enable web search for richer context
  interactiveMode?: boolean; // Enable Interactive Mode for interactive-first generation
  taskEngineMode?: boolean; // Enable vocational task-engine generation path
  /** 学科画像：'cybersecurity' 启用网安定制层（prompt 片段 + procedural-skill 门控）。 */
  subjectProfile?: 'cybersecurity';
  /** 培养方案中的课程编号或名称，用于加载课程上下文。 */
  courseId?: string;
}

// ==================== Stage 1 Output: Scene Outlines (Simplified) ====================

/**
 * Widget outline configuration for interactive scenes
 * Unified for both normal and ultra modes
 */
export interface WidgetOutline {
  // Common field
  concept?: string;

  // Type-specific fields
  keyVariables?: string[]; // simulation
  diagramType?:
    | 'flowchart'
    | 'mindmap'
    | 'hierarchy'
    | 'system'
    | 'attack-tree'
    | 'network-topology'
    | 'crypto-protocol'
    | 'threat-model'
    | 'mitre-matrix'; // diagram
  language?: 'python' | 'javascript' | 'typescript' | 'java' | 'cpp'; // code
  gameType?: 'quiz' | 'puzzle' | 'strategy' | 'card' | 'action'; // game
  visualizationType?: 'molecular' | 'solar' | 'anatomy' | 'geometry' | 'physics' | 'custom'; // visualization3d
  objects?: string[]; // visualization3d
  interactions?: string[]; // visualization3d
  procedureType?: 'repair' | 'assembly' | 'inspection' | 'operation' | 'custom'; // procedural-skill
  task?: string; // procedural-skill - task to perform
  tools?: string[]; // procedural-skill - tools or materials involved
  steps?: string[]; // procedural-skill - ordered procedure steps
  successCriteria?: string[]; // procedural-skill - checks for completion
  errorConsequences?: string[]; // procedural-skill - consequences for unsafe or incorrect actions
  challenge?: string; // game - description of what player does
  playerControls?: string[]; // game - what player controls
  nodeCount?: number; // diagram - approximate node count
  nodes?: Array<{
    id: string;
    label: string;
    parentId?: string;
    icon?: string;
    details?: string;
  }>; // diagram - prescribed nodes and optional hierarchy
  challengeType?: string; // code - type of coding challenge
}

/**
 * Simplified scene outline
 * Gives AI more freedom, only requiring intent description and key points
 */
export interface SceneOutline {
  id: string;
  type: 'slide' | 'quiz' | 'interactive' | 'pbl';
  title: string;
  description: string; // 1-2 sentences describing the purpose
  keyPoints: string[]; // 3-5 core key points
  teachingObjective?: string;
  estimatedDuration?: number; // seconds
  order: number;
  languageNote?: string; // LLM-inferred language note for this scene
  // Suggested image IDs (from PDF-extracted images)
  suggestedImageIds?: string[]; // e.g., ["img_1", "img_3"]
  // AI-generated media requests (when PDF images are insufficient)
  mediaGenerations?: MediaGenerationRequest[]; // e.g., [{ type: 'image', prompt: '...', elementId: 'gen_img_1' }]
  // Quiz-specific config
  quizConfig?: {
    questionCount: number;
    difficulty: 'easy' | 'medium' | 'hard';
    questionTypes: ('single' | 'multiple' | 'text')[];
  };
  /**
   * @deprecated Use widgetType + widgetOutline instead
   * Legacy interactive config - kept for backward compatibility only
   */
  interactiveConfig?: {
    conceptName: string;
    conceptOverview: string;
    designIdea: string;
    subject?: string;
  };
  // PBL-specific config
  pblConfig?: {
    projectTopic: string;
    projectDescription: string;
    targetSkills: string[];
    issueCount?: number;
    /** Opt into role-play scenario planning on top of the standard PBL v2 structure. */
    scenarioRoleplay?: boolean;
    /** Optional scenario brief used only when scenarioRoleplay is true. */
    scenarioBrief?: string;
  };
  // Widget fields (required for type === 'interactive' in unified mode)
  widgetType?: WidgetType;
  widgetOutline?: WidgetOutline;
}

// ==================== Stage 3 Output: Generated Content ====================

import type { PPTElement, SlideBackground } from '@openmaic/dsl';
import type { QuizQuestion } from './stage';

/**
 * AI-generated slide content
 */
export interface GeneratedSlideContent {
  elements: PPTElement[];
  studio?: CoursewareSlideData;
  background?: SlideBackground;
  /** Private, page-specific presenter script synchronized with the active slide. */
  speakerNotes?: string;
  /** Legacy presenter-note field retained for existing lessons and editors. */
  remark?: string;
  layout?: string;
  generationFallback?: boolean;
}

/**
 * AI-generated quiz content
 */
export interface GeneratedQuizContent {
  questions: QuizQuestion[];
  generationFallback?: boolean;
}

// ==================== Interactive Generation Types ====================

import type { WidgetConfig, WidgetType } from './widgets';

/**
 * Scientific model output from scientific modeling stage
 */
export interface ScientificModel {
  core_formulas: string[];
  mechanism: string[];
  constraints: string[];
  forbidden_errors: string[];
}

/**
 * AI-generated interactive content
 */
export interface GeneratedInteractiveContent {
  debate?: import('@/lib/debate/schema').DebateSpec;
  debateArtifactId?: string;
  html: string;
  scientificModel?: ScientificModel;
  widgetType?: WidgetType;
  widgetConfig?: WidgetConfig;
  generationFallback?: boolean;
  renderingMode?: 'animated-html' | 'cinematic-v1' | 'process-v1' | 'teaching-demo-v1';
  teachingDemo?: {
    version: 'teaching-demo-v1'; profile: import('@/lib/teaching-demo/profiles').TeachingDemoProfileId;
    requestHash: string; sourceSha256: string; modelCalls: number;
    browser: import('@/lib/teaching-demo/render-client').TeachingDemoInspection['evidence'];
    algorithmScope: 'independent-bounded-oracles';
  };
  processScene?: import('@/lib/process/schema').ProcessScene;
  processIntent?: import('@/lib/cinematic/capabilities').VisualGenerationIntent;
  processValidation?: {
    status: 'deterministic-process-verified'; runtimeVersion: string; testCount: number; totalSteps: number;
    reviewScope?: 'revision-delta-and-dependencies' | 'full-generation';
    referenceSceneId?: string;
    revisionPlan?: {changes:Array<{path:string;reason:string}>};
    review: { faithful: boolean; scientificallySound: boolean; causalInteraction: boolean; issues: string[]; advisoryIssues?:string[]; preExistingIssues?: string[] };
    reviewStatus?: 'verified' | 'advisory';
    testSource?: 'deterministic-branch-exploration-v1';
    presentationWarnings?:string[];
    decisionEvidence?: ReturnType<typeof import('@/lib/server/process-quality').validateProcessPackage>['decisionEvidence'];
    residualClosure?: {
      mode: 'residual-closure';
      residualIssues: string[];
      checks: Array<{issue:string; resolved:boolean; evidence:string}>;
    };
    attempts: Array<{ attempt: number; issue: string }>;
    browserValidation: 'PASSED' | 'NOT_PERFORMED';
    qualityProfile?: {id:'openmaic-gold-v1'; score:number; contract:'causal-state-browser-v1'; deterministicTests:number};
    browserRender?: import('@/lib/process/render-client').ProcessRenderInspection['evidence'];
  };
  cinematicIntent?: import('@/lib/cinematic/capabilities').VisualGenerationIntent;
  cinematicScene?: import('@/lib/cinematic/schema').CinematicScene;
  cinematicDirection?: {
    title: string;
    visualThesis: string;
    artDirection: string;
    objectives: string[];
    shots: Array<{title: string; purpose: string; visibleChange: string; composition: string}>;
    groundingReview?: {
      issues: string[];
      patchCount: number;
      finalIssues?: string[];
      history?: Array<{issues: string[]; patchCount: number}>;
      method?: 'model-semantic-review';
    };
  };
  cinematicValidation?: {
    status: 'STRUCTURE_VALIDATED' | 'COPY_VALIDATED_SCENE_UNCHANGED';
    rendererVersion: string;
    stages: string[];
    shots: number;
    modelCount: number;
    visualReview: 'REQUIRED' | 'APPROVED';
    geometricQuality?: import('@/lib/cinematic/quality').CinematicQualityReport;
    assembly?: {version: string; placements: number; portAnchors: number; coordinateSpace: string};
    repair?: {
      geometryRepairs: number;
      attempts: Array<{
        attempt: number;
        status: string;
        issues: unknown[];
        assembly?: {version: string; placements: number; portAnchors: number; coordinateSpace: string};
      }>;
      semanticRepairs: number;
      geometryLimitPerPass: number;
      semanticLimit: number;
    };
    humanReview?: 'NOT_PERFORMED';
    runtimeRender?: 'PASSED' | 'NOT_PERFORMED';
    browserRender?: import('@/lib/cinematic/render-client').CinematicRenderInspection['evidence'];
  };
}

// ==================== Legacy Types (for compatibility) ====================

export interface SuggestedSlideElement {
  type: 'text' | 'image' | 'shape' | 'chart' | 'latex' | 'line';
  purpose: 'title' | 'subtitle' | 'content' | 'example' | 'diagram' | 'formula' | 'highlight';
  contentHint: string;
  position?: 'top' | 'center' | 'bottom' | 'left' | 'right';
  chartType?: 'bar' | 'line' | 'pie' | 'radar';
  textOutline?: string[];
}

export interface SuggestedQuizQuestion {
  type: 'single' | 'multiple' | 'short_answer';
  questionOutline: string;
  suggestedOptions?: string[];
  targetConceptId?: string;
  difficulty: 'easy' | 'medium' | 'hard';
}

export interface SuggestedAction {
  type: ActionType;
  description: string;
  timing?: 'start' | 'middle' | 'end' | 'after-content';
}
