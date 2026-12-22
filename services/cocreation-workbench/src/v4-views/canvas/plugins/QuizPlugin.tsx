import React, { useMemo, useState } from 'react';
import { Check, CheckCircle2, Code2, FileText, RotateCcw, XCircle } from 'lucide-react';
import type {
  AnyRecord,
  CanvasViewMode,
  EditableVirtualFile,
  PreviewLensMode,
} from '../../shared/v4-types';

export interface QuizPluginProps {
  artifact: AnyRecord;
  viewMode: CanvasViewMode;
  previewLens: PreviewLensMode;
  virtualFiles: EditableVirtualFile[];
  isReadonly: boolean;
  onChangeFileContent: (path: string, nextContent: string) => void;
}

interface QuizQuestionItem {
  id: string;
  stem: string;
  type: 'single' | 'multiple' | 'short';
  options: string[];
  answer: string;
  explanation?: string;
  points?: number;
}

function parseQuizQuestions(raw: string): QuizQuestionItem[] {
  try {
    const parsed = JSON.parse(raw);
    const list: AnyRecord[] = Array.isArray(parsed?.questions)
      ? parsed.questions
      : Array.isArray(parsed)
        ? parsed
        : [];
    return list.map((q, idx) => ({
      id: String(q.id || `q_${idx + 1}`),
      stem: String(q.stem || q.prompt || q.question || `第 ${idx + 1} 题`),
      type: q.type === 'short' || !Array.isArray(q.options) || q.options.length === 0 ? 'short' : 'single',
      options: Array.isArray(q.options) ? q.options.map((o: AnyRecord) => (typeof o === 'string' ? o : String(o.text || o.label || o))) : [],
      answer: String(q.answer ?? q.correctAnswer ?? ''),
      explanation: q.explanation ? String(q.explanation) : undefined,
      points: typeof q.points === 'number' ? q.points : 10,
    }));
  } catch {
    return [];
  }
}

export function QuizPlugin({
  viewMode,
  previewLens,
  virtualFiles,
  isReadonly,
  onChangeFileContent,
}: QuizPluginProps) {
  const file = virtualFiles[0] || {
    path: 'quiz.json',
    label: '测验题库',
    language: 'json',
    content: '{"questions":[]}',
  };

  const [sourceView, setSourceView] = useState(false);
  const [trialAnswers, setTrialAnswers] = useState<Record<string, string>>({});
  const [submitted, setSubmitted] = useState(false);

  const questions = useMemo(() => parseQuizQuestions(file.content), [file.content]);

  const updateQuestion = (index: number, patch: Partial<QuizQuestionItem>) => {
    if (isReadonly) return;
    try {
      const parsed = JSON.parse(file.content);
      const list = Array.isArray(parsed?.questions) ? [...parsed.questions] : [];
      if (!list[index]) return;
      list[index] = { ...list[index], ...patch };
      onChangeFileContent(file.path, JSON.stringify({ ...parsed, questions: list }, null, 2));
    } catch {
      return;
    }
  };

  if (viewMode === 'preview') {
    const totalPoints = questions.reduce((sum, q) => sum + (q.points || 10), 0);
    const earnedPoints = questions.reduce((sum, q) => {
      const picked = (trialAnswers[q.id] || '').trim();
      if (q.type === 'single' && picked && picked === q.answer) return sum + (q.points || 10);
      return sum;
    }, 0);

    return (
      <div style={{ flex: 1, overflowY: 'auto', padding: '20px 28px 80px' }}>
        <div style={{ maxWidth: 680, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <span style={{ fontSize: 13.5, color: 'var(--cgpt-text-secondary)' }}>
              共 {questions.length} 题 · 总分 {totalPoints} 分
              {submitted ? ` · 试做客观题得分 ${earnedPoints} / ${totalPoints}` : ''}
            </span>
            {submitted ? (
              <button
                type="button"
                className="v4-pill-btn"
                onClick={() => {
                  setSubmitted(false);
                  setTrialAnswers({});
                }}
              >
                <RotateCcw size={13} />
                <span>重新试做</span>
              </button>
            ) : (
              <button
                type="button"
                className="v4-pill-btn is-primary"
                disabled={questions.length === 0}
                onClick={() => setSubmitted(true)}
              >
                <Check size={13} />
                <span>提交试做判分</span>
              </button>
            )}
          </div>

          {questions.map((q, idx) => {
            const picked = trialAnswers[q.id] || '';
            const isCorrect = picked && picked === q.answer;
            const showAnswer = previewLens === 'teacher' || submitted;

            return (
              <section
                key={q.id}
                style={{
                  padding: '16px 18px',
                  borderRadius: 14,
                  border: '1px solid var(--cgpt-border-default)',
                  background: 'var(--cgpt-bg-elevated)',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, marginBottom: 10 }}>
                  <strong style={{ fontSize: 15 }}>
                    {idx + 1}. {q.stem}
                  </strong>
                  <span style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)', flexShrink: 0 }}>
                    {q.points || 10} 分
                  </span>
                </div>

                {q.type === 'single' ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {q.options.map((opt, oIdx) => {
                      const letter = String.fromCharCode(65 + oIdx);
                      const isPicked = picked === opt || picked === letter;
                      const isRightOpt = q.answer === opt || q.answer === letter;
                      return (
                        <button
                          key={oIdx}
                          type="button"
                          onClick={() => !submitted && setTrialAnswers((prev) => ({ ...prev, [q.id]: opt }))}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            gap: 10,
                            padding: '9px 12px',
                            borderRadius: 10,
                            border: `1px solid ${
                              showAnswer && isRightOpt
                                ? 'var(--cgpt-accent-brand)'
                                : isPicked
                                  ? 'var(--cgpt-action-invert-bg)'
                                  : 'var(--cgpt-border-subtle)'
                            }`,
                            background:
                              showAnswer && isRightOpt
                                ? 'rgba(16, 163, 127, 0.1)'
                                : isPicked
                                  ? 'var(--cgpt-bg-hover)'
                                  : 'transparent',
                            color: 'var(--cgpt-text-primary)',
                            textAlign: 'left',
                            fontSize: 14,
                            cursor: submitted ? 'default' : 'pointer',
                          }}
                        >
                          <span style={{ fontWeight: 600, width: 20 }}>{letter}.</span>
                          <span style={{ flex: 1 }}>{opt}</span>
                          {showAnswer && isRightOpt && (
                            <CheckCircle2 size={15} style={{ color: 'var(--cgpt-accent-brand)' }} />
                          )}
                          {submitted && isPicked && !isRightOpt && (
                            <XCircle size={15} style={{ color: 'var(--cgpt-status-danger)' }} />
                          )}
                        </button>
                      );
                    })}
                  </div>
                ) : (
                  <textarea
                    rows={3}
                    placeholder="输入简答题作答内容…"
                    value={picked}
                    disabled={submitted}
                    onChange={(e) => setTrialAnswers((prev) => ({ ...prev, [q.id]: e.target.value }))}
                    style={{
                      width: '100%',
                      padding: 10,
                      borderRadius: 10,
                      border: '1px solid var(--cgpt-border-default)',
                      background: 'var(--cgpt-bg-primary)',
                      color: 'var(--cgpt-text-primary)',
                      font: '14px/1.5 var(--cgpt-font-sans)',
                      boxSizing: 'border-box',
                    }}
                  />
                )}

                {showAnswer && (q.explanation || q.answer) && (
                  <div
                    style={{
                      marginTop: 10,
                      padding: '8px 12px',
                      borderRadius: 10,
                      background: 'var(--cgpt-bg-sidebar)',
                      fontSize: 12.5,
                      color: 'var(--cgpt-text-secondary)',
                    }}
                  >
                    <div>
                      <strong style={{ color: isCorrect || previewLens === 'teacher' ? 'var(--cgpt-accent-brand)' : 'var(--cgpt-text-primary)' }}>
                        参考答案：
                      </strong>
                      {q.answer}
                    </div>
                    {q.explanation && <div style={{ marginTop: 4 }}>解析：{q.explanation}</div>}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      <div style={{ padding: '10px 20px 6px', display: 'flex', justifyContent: 'flex-end' }}>
        <button
          type="button"
          className="v4-pill-btn"
          style={{ height: 28, fontSize: 12 }}
          onClick={() => setSourceView((v) => !v)}
        >
          {sourceView ? <FileText size={13} /> : <Code2 size={13} />}
          <span>{sourceView ? '结构化题卡编辑' : 'JSON 源码视图'}</span>
        </button>
      </div>

      {sourceView || questions.length === 0 ? (
        <textarea
          readOnly={isReadonly}
          aria-label="测验 JSON 源码"
          value={file.content}
          onChange={(e) => onChangeFileContent(file.path, e.target.value)}
          style={{
            flex: 1,
            width: '100%',
            padding: '12px 24px 80px',
            border: 'none',
            background: 'var(--cgpt-code-bg)',
            color: 'var(--cgpt-text-primary)',
            font: '13.5px/1.55 var(--cgpt-font-mono)',
            resize: 'none',
            outline: 'none',
            boxSizing: 'border-box',
          }}
        />
      ) : (
        <div style={{ flex: 1, overflowY: 'auto', padding: '8px 24px 80px', display: 'flex', flexDirection: 'column', gap: 12 }}>
          {questions.map((q, idx) => (
            <div
              key={q.id}
              style={{
                padding: 14,
                borderRadius: 12,
                border: '1px solid var(--cgpt-border-subtle)',
                background: 'var(--cgpt-bg-elevated)',
              }}
            >
              <div style={{ fontSize: 12, color: 'var(--cgpt-text-tertiary)', marginBottom: 4 }}>
                题目 #{idx + 1} · {q.points || 10} 分
              </div>
              <input
                type="text"
                readOnly={isReadonly}
                value={q.stem}
                onChange={(e) => updateQuestion(idx, { stem: e.target.value })}
                style={{
                  width: '100%',
                  padding: '6px 8px',
                  borderRadius: 8,
                  border: '1px solid var(--cgpt-border-subtle)',
                  background: 'var(--cgpt-bg-primary)',
                  color: 'var(--cgpt-text-primary)',
                  fontSize: 14,
                  fontWeight: 500,
                  boxSizing: 'border-box',
                }}
              />
              {q.options.length > 0 && (
                <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 4 }}>
                  {q.options.map((opt, oIdx) => (
                    <div key={oIdx} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                      <span style={{ color: 'var(--cgpt-text-tertiary)', width: 18 }}>
                        {String.fromCharCode(65 + oIdx)}.
                      </span>
                      <span style={{ flex: 1 }}>{opt}</span>
                      {q.answer === opt && (
                        <span style={{ fontSize: 11.5, color: 'var(--cgpt-accent-brand)' }}>✓ 标准答案</span>
                      )}
                    </div>
                  ))}
                </div>
              )}
              {q.explanation && (
                <div style={{ marginTop: 8, fontSize: 12.5, color: 'var(--cgpt-text-secondary)' }}>
                  解析：{q.explanation}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
