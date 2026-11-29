"use client";

import React, { useState } from "react";
import {
  GraduationCap,
  Sparkles,
  CheckCircle2,
  AlertCircle,
  Send,
  BookOpen,
  Target,
  ShieldAlert,
  Clock,
} from "lucide-react";
import {
  InterviewPlan,
  InterviewQuestion,
  PracticeFeedback,
  interviewsApi,
  researchApi,
} from "@/lib/api";
import { SourceCitationCards } from "@/components/SourceCitationCards";

export const InterviewPrepView: React.FC = () => {
  const [companyName, setCompanyName] = useState("CloudScale Data Technologies");
  const [roleTitle, setRoleTitle] = useState("Senior Backend Engineer");
  const [seniority, setSeniority] = useState("senior");
  const [skillsInput, setSkillsInput] = useState("Python, FastAPI, PostgreSQL, Kubernetes");

  const [plan, setPlan] = useState<InterviewPlan | null>(null);
  const [isGenerating, setIsGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [selectedQuestion, setSelectedQuestion] = useState<InterviewQuestion | null>(null);
  const [answerText, setAnswerText] = useState("");
  const [isEvaluating, setIsEvaluating] = useState(false);
  const [feedback, setFeedback] = useState<PracticeFeedback | null>(null);

  const handleGeneratePlan = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsGenerating(true);
    setError(null);
    setFeedback(null);
    try {
      const skills = skillsInput
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const generated = await interviewsApi.generatePlan({
        user_id: "usr_demo_01",
        company_name: companyName,
        role_title: roleTitle,
        seniority,
        skills_required: skills,
        save_to_db: false,
      });
      setPlan(generated);
      if (generated.questions.length > 0) {
        setSelectedQuestion(generated.questions[0]);
      }
    } catch (err: any) {
      setError(err?.message || "Failed to generate interview plan.");
    } finally {
      setIsGenerating(false);
    }
  };

  const handleEvaluateAnswer = async () => {
    if (!selectedQuestion || !answerText.trim()) return;
    setIsEvaluating(true);
    setError(null);
    try {
      const result = await interviewsApi.evaluateMockAnswer({
        user_id: "usr_demo_01",
        plan_id: plan?.id,
        question_id: selectedQuestion.id,
        question_text: selectedQuestion.question,
        category: selectedQuestion.category,
        recommended_framing: selectedQuestion.recommended_framing,
        rubric_points: selectedQuestion.rubric_points,
        answer_text: answerText,
        save_to_db: false,
      });
      setFeedback(result);
    } catch (err: any) {
      setError(err?.message || "Failed to evaluate mock interview answer.");
    } finally {
      setIsEvaluating(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header & Plan Generator Form */}
      <div className="p-5 bg-app-card rounded-xl border border-border-default shadow-dark-sm space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center space-x-3">
            <div className="p-2.5 rounded-lg bg-accent-primary/10 border border-accent-primary/20 text-accent-secondary">
              <GraduationCap className="w-5 h-5" />
            </div>
            <div>
              <h3 className="text-sm font-bold text-content-primary">
                Interview Preparation & Text Mock Interview Coach
              </h3>
              <p className="text-xs text-content-secondary">
                Cited company intelligence, seniority-calibrated question sets, and transparent 1–5 rubric scoring.
              </p>
            </div>
          </div>
        </div>

        <form onSubmit={handleGeneratePlan} className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <input
            type="text"
            value={companyName}
            onChange={(e) => setCompanyName(e.target.value)}
            placeholder="Company name"
            className="px-3 py-2 text-xs rounded-lg bg-app-bg border border-border-default text-content-primary focus:outline-none focus:border-accent-primary"
            required
          />
          <input
            type="text"
            value={roleTitle}
            onChange={(e) => setRoleTitle(e.target.value)}
            placeholder="Target role title"
            className="px-3 py-2 text-xs rounded-lg bg-app-bg border border-border-default text-content-primary focus:outline-none focus:border-accent-primary"
            required
          />
          <select
            value={seniority}
            onChange={(e) => setSeniority(e.target.value)}
            className="px-3 py-2 text-xs rounded-lg bg-app-bg border border-border-default text-content-primary focus:outline-none focus:border-accent-primary"
          >
            <option value="junior">Junior / Entry</option>
            <option value="mid">Mid-Level</option>
            <option value="senior">Senior</option>
            <option value="staff">Staff / Lead / Principal</option>
          </select>
          <button
            type="submit"
            disabled={isGenerating}
            className="flex items-center justify-center space-x-2 px-4 py-2 rounded-lg bg-accent-primary hover:bg-accent-primary/90 text-white text-xs font-semibold transition-colors disabled:opacity-50"
          >
            <Sparkles className="w-3.5 h-3.5" />
            <span>{isGenerating ? "Generating Plan..." : "Generate Cited Plan"}</span>
          </button>
        </form>

        <div className="flex items-center space-x-2">
          <span className="text-[11px] text-content-muted whitespace-nowrap">Key Skills:</span>
          <input
            type="text"
            value={skillsInput}
            onChange={(e) => setSkillsInput(e.target.value)}
            placeholder="Comma-separated skills (e.g. Python, FastAPI, PostgreSQL)"
            className="flex-1 px-3 py-1.5 text-xs rounded-lg bg-app-bg border border-border-default text-content-secondary focus:outline-none focus:border-accent-primary"
          />
        </div>

        {error && (
          <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center space-x-2">
            <AlertCircle className="w-4 h-4 flex-shrink-0" />
            <span>{error}</span>
          </div>
        )}
      </div>

      {/* Plan Results & Interactive Mock Interview */}
      {plan && (
        <div className="space-y-6">
          {/* Summary + Focus Areas */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="lg:col-span-2 p-4 bg-app-card rounded-xl border border-border-default space-y-3">
              <div className="flex items-center space-x-2 text-xs font-bold text-content-primary">
                <BookOpen className="w-4 h-4 text-accent-secondary" />
                <span>Grounded Company & Role Brief</span>
              </div>
              <p className="text-xs text-content-secondary leading-relaxed">
                {plan.company_research_summary}
              </p>
              <div className="pt-2 border-t border-border-default/60 space-y-1.5">
                <div className="text-[11px] font-semibold text-content-primary flex items-center space-x-1.5">
                  <Clock className="w-3.5 h-3.5 text-accent-purple" />
                  <span>Suggested Study Timeline</span>
                </div>
                <ul className="space-y-1">
                  {plan.study_timeline.map((step, idx) => (
                    <li key={idx} className="text-xs text-content-secondary">
                      • {step}
                    </li>
                  ))}
                </ul>
              </div>
            </div>

            <div className="p-4 bg-app-card rounded-xl border border-border-default space-y-2.5">
              <div className="flex items-center space-x-2 text-xs font-bold text-content-primary">
                <Target className="w-4 h-4 text-accent-emerald" />
                <span>Focus Areas ({plan.seniority})</span>
              </div>
              <ul className="space-y-1.5">
                {plan.focus_areas.map((area, idx) => (
                  <li
                    key={idx}
                    className="text-xs text-content-secondary bg-app-bg/60 px-2.5 py-1.5 rounded-lg border border-border-subtle"
                  >
                    {area}
                  </li>
                ))}
              </ul>
            </div>
          </div>

          {/* Interactive Question Selector + Mock Interview Evaluator */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            {/* Question List */}
            <div className="lg:col-span-5 space-y-3">
              <h4 className="text-xs font-bold uppercase tracking-wider text-content-muted">
                Curated Questions ({plan.questions.length})
              </h4>
              <div className="space-y-2">
                {plan.questions.map((q) => {
                  const isSelected = selectedQuestion?.id === q.id;
                  return (
                    <button
                      key={q.id}
                      onClick={() => {
                        setSelectedQuestion(q);
                        setFeedback(null);
                      }}
                      className={`w-full text-left p-3.5 rounded-xl border transition-all space-y-1.5 ${
                        isSelected
                          ? "bg-accent-primary/10 border-accent-primary/50"
                          : "bg-app-card border-border-default hover:border-zinc-700"
                      }`}
                    >
                      <div className="flex items-center justify-between text-[10px] font-semibold uppercase">
                        <span className="text-accent-secondary">{q.category.replace("_", " ")}</span>
                        <span className="text-content-muted">{q.recommended_framing}</span>
                      </div>
                      <p className="text-xs text-content-primary leading-snug">{q.question}</p>
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Mock Practice Panel */}
            <div className="lg:col-span-7 p-5 bg-app-card rounded-xl border border-border-default space-y-4">
              {selectedQuestion ? (
                <>
                  <div className="space-y-2">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="px-2 py-0.5 rounded bg-accent-purple/10 text-accent-purple border border-accent-purple/25 font-semibold uppercase">
                        {selectedQuestion.category.replace("_", " ")}
                      </span>
                      <span className="text-content-muted">
                        Recommended Framing: <strong className="text-content-primary">{selectedQuestion.recommended_framing}</strong>
                      </span>
                    </div>
                    <h4 className="text-sm font-semibold text-content-primary">
                      {selectedQuestion.question}
                    </h4>
                    <div className="p-2.5 rounded-lg bg-app-bg/70 border border-border-subtle space-y-1">
                      <span className="text-[10px] font-semibold uppercase text-content-muted">
                        Evaluation Rubric Criteria:
                      </span>
                      <ul className="space-y-0.5">
                        {selectedQuestion.rubric_points.map((pt, i) => (
                          <li key={i} className="text-xs text-content-secondary">
                            • {pt}
                          </li>
                        ))}
                      </ul>
                    </div>
                  </div>

                  <div className="space-y-2">
                    <textarea
                      rows={5}
                      value={answerText}
                      onChange={(e) => setAnswerText(e.target.value)}
                      placeholder="Write your mock interview answer here (aim for structured Situation, Task, Action, Result or clear technical breakdown with concrete metrics)..."
                      className="w-full p-3 text-xs rounded-xl bg-app-bg border border-border-default text-content-primary focus:outline-none focus:border-accent-primary"
                    />
                    <div className="flex justify-end">
                      <button
                        onClick={handleEvaluateAnswer}
                        disabled={isEvaluating || !answerText.trim()}
                        className="flex items-center space-x-2 px-4 py-2 rounded-lg bg-accent-emerald hover:bg-accent-emerald/90 text-white text-xs font-semibold transition-colors disabled:opacity-50"
                      >
                        <Send className="w-3.5 h-3.5" />
                        <span>{isEvaluating ? "Scoring..." : "Evaluate Answer"}</span>
                      </button>
                    </div>
                  </div>

                  {feedback && (
                    <div className="pt-4 border-t border-border-default space-y-4">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-bold text-content-primary">
                          Rubric Evaluation
                        </span>
                        <span className="px-2.5 py-1 rounded-full text-xs font-bold bg-accent-primary/15 text-accent-secondary border border-accent-primary/30">
                          Overall Score: {feedback.rubric_score} / 100
                        </span>
                      </div>

                      {/* 1-5 Dimension Grid */}
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                        {feedback.dimension_scores.map((dim) => (
                          <div
                            key={dim.dimension}
                            className="p-2.5 rounded-lg bg-app-bg border border-border-subtle space-y-1"
                            title={dim.rationale}
                          >
                            <div className="text-[11px] text-content-muted">{dim.dimension}</div>
                            <div className="text-sm font-bold text-content-primary">
                              {dim.score} <span className="text-[11px] font-normal text-content-muted">/ 5</span>
                            </div>
                          </div>
                        ))}
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                        <div className="p-3 rounded-lg bg-emerald-500/5 border border-emerald-500/20 space-y-1.5">
                          <div className="font-semibold text-emerald-400 flex items-center space-x-1">
                            <CheckCircle2 className="w-3.5 h-3.5" />
                            <span>Strengths</span>
                          </div>
                          {feedback.strengths.map((s, i) => (
                            <p key={i} className="text-[11px] text-content-secondary">
                              • {s}
                            </p>
                          ))}
                        </div>
                        <div className="p-3 rounded-lg bg-amber-500/5 border border-amber-500/20 space-y-1.5">
                          <div className="font-semibold text-amber-400 flex items-center space-x-1">
                            <AlertCircle className="w-3.5 h-3.5" />
                            <span>Gaps & Next Actions</span>
                          </div>
                          {feedback.gaps.map((g, i) => (
                            <p key={i} className="text-[11px] text-content-secondary">
                              • {g}
                            </p>
                          ))}
                          {feedback.next_actions.map((n, i) => (
                            <p key={`na_${i}`} className="text-[11px] text-amber-300/90">
                              → {n}
                            </p>
                          ))}
                        </div>
                      </div>

                      <div className="flex items-center space-x-2 text-[11px] text-content-muted bg-zinc-900/50 px-3 py-2 rounded-lg border border-border-subtle">
                        <ShieldAlert className="w-3.5 h-3.5 flex-shrink-0 text-content-muted" />
                        <span>{feedback.disclaimer}</span>
                      </div>
                    </div>
                  )}
                </>
              ) : (
                <div className="text-xs text-content-muted py-12 text-center">
                  Select a question on the left to start practicing.
                </div>
              )}
            </div>
          </div>

          {/* Phase 4 Source Citation Cards integrated directly */}
          <SourceCitationCards
            sources={plan.sources}
            companyName={plan.company_name}
            onReportSource={async (sourceId, reason) => {
              await researchApi.reportSource(sourceId, reason);
            }}
            onDeleteSource={async (sourceId) => {
              await researchApi.deleteSource(sourceId);
            }}
          />
        </div>
      )}
    </div>
  );
};
