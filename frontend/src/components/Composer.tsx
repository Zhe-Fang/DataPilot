import { useEffect, useRef } from 'react';
import { BookOpen, Check, FileSpreadsheet, Plus, ScanSearch, Square, X } from 'lucide-react';
import type { AgentLoopMode, DatasetView } from '../types';
import { isGuidanceQuestion } from '../utils';

interface ComposerProps {
  datasets: DatasetView[];
  selectedDatasetIds: string[];
  question: string;
  ragEnabled: boolean;
  ragAvailable: boolean;
  loopMode: AgentLoopMode;
  agentLoopAvailable: boolean;
  onChangeLoopMode: (mode: AgentLoopMode) => void;
  authorizePython: boolean;
  running: boolean;
  submitting: boolean;
  canceling: boolean;
  hasPendingInterrupt: boolean;
  onChangeQuestion: (val: string) => void;
  onToggleRag: () => void;
  onToggleAuthorizePython: (checked: boolean) => void;
  onRemoveDatasetSelection: (datasetId: string) => void;
  onClickDatasetChip: () => void;
  onClickUpload: () => void;
  onClickScenarios: () => void;
  onSubmit: () => void;
  onCancelRun: () => void;
}

export default function Composer({
  datasets,
  selectedDatasetIds,
  question,
  ragEnabled,
  ragAvailable,
  loopMode,
  agentLoopAvailable,
  onChangeLoopMode,
  authorizePython,
  running,
  submitting,
  canceling,
  hasPendingInterrupt,
  onChangeQuestion,
  onToggleRag,
  onToggleAuthorizePython,
  onRemoveDatasetSelection,
  onClickDatasetChip,
  onClickUpload,
  onClickScenarios,
  onSubmit,
  onCancelRun,
}: ComposerProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(Math.max(el.scrollHeight, 52), 156)}px`;
  }, [question]);

  const datasetMap = new Map(datasets.map((d) => [d.dataset_id, d]));
  const selectedDatasets = selectedDatasetIds
    .map((id) => datasetMap.get(id))
    .filter((d): d is DatasetView => Boolean(d));
  const isGuidance = isGuidanceQuestion(question);
  const agentLoop = loopMode !== 'off';
  const review = loopMode === 'review';
  const loopDisabled = !agentLoopAvailable || running || submitting || hasPendingInterrupt;

  const canSend =
    !running &&
    !submitting &&
    !hasPendingInterrupt &&
    question.trim().length > 0 &&
    (selectedDatasets.length > 0 || isGuidance);

  return (
    <div className="dp-composer-wrap">
      <div className="dp-composer">
        <div className="dp-composer-top">
          {selectedDatasets.map((ds) => (
            <span key={ds.dataset_id} className="dp-ds-chip" title={`${ds.original_name} (${ds.dataset_id})`}>
              <FileSpreadsheet size={13} color="var(--dp-secondary)" />
              <button
                type="button"
                className="dp-ds-chip-name"
                style={{ border: 'none', background: 'transparent', padding: 0 }}
                onClick={onClickDatasetChip}
              >
                {ds.original_name}
              </button>
              <button
                type="button"
                className="dp-ds-chip-x"
                onClick={() => onRemoveDatasetSelection(ds.dataset_id)}
                title="本次分析移出该数据集"
                aria-label={`移出 ${ds.original_name}`}
              >
                <X size={13} />
              </button>
            </span>
          ))}

          <button
            type="button"
            className="dp-composer-action-chip"
            onClick={onClickUpload}
            disabled={running}
          >
            <Plus size={13} />
            <span>上传表格</span>
          </button>
          <button
            type="button"
            className="dp-composer-action-chip"
            onClick={onClickScenarios}
            disabled={running}
          >
            <Plus size={13} />
            <span>示例场景</span>
          </button>
        </div>

        {running && (
          <small role="status">可以切换会话。所有页面断线满 30 秒后，系统将尝试取消本次分析。</small>
        )}

        <textarea
          ref={textareaRef}
          className="dp-composer-textarea"
          value={question}
          rows={1}
          disabled={running || hasPendingInterrupt}
          placeholder={
            hasPendingInterrupt
              ? '请先完成上方的口径确认或取消澄清，再继续提问…'
              : selectedDatasets.length === 0
                ? '可以先说“你好”或问“怎么用”。分析前请上传表格或选择示例…'
                : '输入分析问题，或点击表格任意行发起追问…（Enter 发送，Shift+Enter 换行）'
          }
          onChange={(e) => onChangeQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              if (canSend) onSubmit();
            }
          }}
        />

        {review && !isGuidance && !running && (
          <small role="status">仅审查本次回答，最多额外调用模型 2 次。</small>
        )}
        <div className="dp-composer-bottom">
          <div className="dp-composer-toggles">
            {agentLoopAvailable ? (
              <div className="dp-segmented" role="group" aria-label="分析模式">
                <button
                  type="button"
                  className={`dp-seg-btn dp-seg-btn-sm ${agentLoop ? 'is-active' : ''}`}
                  disabled={loopDisabled}
                  aria-pressed={agentLoop}
                  onClick={() => onChangeLoopMode(agentLoop ? loopMode : 'standard')}
                  title="模型根据结果继续查询，最多 7 轮决策、12 步计算。可能产生多次模型费用。"
                >智能分析</button>
                <button
                  type="button"
                  className={`dp-seg-btn dp-seg-btn-sm ${!agentLoop ? 'is-active' : ''}`}
                  disabled={loopDisabled}
                  aria-pressed={!agentLoop}
                  onClick={() => onChangeLoopMode('off')}
                  title="适合固定报表、多表关联和逐行查看证据。启用模型后仍可能调用模型。"
                >经典报表</button>
              </div>
            ) : (
              <span className="dp-chip" title="连接支持工具调用的模型后可使用智能分析">经典报表</span>
            )}

            {agentLoop && !isGuidance && (
              <button
                type="button"
                className={`dp-rag-toggle ${review ? 'is-on' : ''}`}
                disabled={loopDisabled}
                aria-pressed={review}
                onClick={() => onChangeLoopMode(review ? 'standard' : 'review')}
                title="模型独立审查一次，发现冲突后由原模型复核。最多额外 2 次计费调用。"
              >
                {review ? <Check size={14} strokeWidth={2.4} /> : <ScanSearch size={14} />}
                <span>深度审查</span>
              </button>
            )}

            <button
              type="button"
              className={`dp-rag-toggle ${ragEnabled ? 'is-on' : ''}`}
              disabled={!ragAvailable || running}
              onClick={onToggleRag}
              title={ragAvailable ? '开启后规划阶段将检索离线业务词典统一指标口径' : '离线词典未就绪'}
            >
              {ragEnabled ? <Check size={14} strokeWidth={2.4} /> : <BookOpen size={13} />}
              <span>业务词典</span>
            </button>

            <label
              className={`dp-python-toggle ${authorizePython ? 'is-on' : ''}`}
              title="高权限开关：仅对本次发送生效，提交或切换会话后自动取消"
            >
              <input
                type="checkbox"
                checked={authorizePython}
                disabled={running}
                onChange={(e) => onToggleAuthorizePython(e.target.checked)}
              />
              <span>本次允许 Python</span>
            </label>
          </div>

          {running ? (
            <button
              type="button"
              className="dp-send-btn is-cancel"
              disabled={canceling}
              onClick={onCancelRun}
            >
              <Square size={12} fill="currentColor" />
              <span>{canceling ? '正在取消…' : '取消运行'}</span>
            </button>
          ) : (
            <button
              type="button"
              className="dp-send-btn"
              disabled={!canSend}
              onClick={onSubmit}
            >
              <span>{submitting ? '提交中…' : isGuidance ? '发送' : '发送分析'}</span>
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
