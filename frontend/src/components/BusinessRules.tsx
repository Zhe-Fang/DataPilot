import { useEffect, useState } from 'react';
import { Pencil, Plus, Trash2 } from 'lucide-react';
import { ApiError, deleteBusinessRule, listBusinessRules, saveBusinessRule } from '../api';
import type { BusinessRule, DatasetView } from '../types';

interface Props {
  sessionId: string;
  datasets: DatasetView[];
  selectedDatasetIds: string[];
  busy: boolean;
}

function sourceLabel(name: string, sheet: string | null) {
  return sheet ? `${name} · ${sheet}` : name;
}

export default function BusinessRules({ sessionId, datasets, selectedDatasetIds, busy }: Props) {
  const [rules, setRules] = useState<BusinessRule[] | null>(null);
  const [editing, setEditing] = useState<BusinessRule | 'new' | null>(null);
  const [target, setTarget] = useState('');
  const [removing, setRemoving] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const available = datasets.filter(d => d.cached_profile);
  const selected = selectedDatasetIds.length === 1 ? selectedDatasetIds[0] : '';
  const dataset = available.find(d => d.dataset_id === target);
  const existing = editing === 'new' ? null : editing;
  const locked = busy || saving;

  useEffect(() => {
    let cancelled = false;
    setError('');
    listBusinessRules(sessionId).then(({ rules }) => {
      if (!cancelled) setRules(rules);
    }).catch(() => {
      if (!cancelled) setError('加载口径记忆失败，请重试。');
    });
    return () => { cancelled = true; };
  }, [sessionId, attempt]);

  function edit(rule: BusinessRule | 'new' | null) {
    setError('');
    setRemoving(null);
    setEditing(rule);
    setTarget(rule === 'new' && available.some(d => d.dataset_id === selected) ? selected : '');
  }

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const name = String(form.get('name') ?? '').trim();
    const definition = String(form.get('definition') ?? '').trim();
    if (!name || !definition) return setError('请填写口径名称和定义。');
    const binding = existing ? { id: existing.id, dataset } : dataset && { dataset };
    if (!binding) return setError('请选择一张已探查结构的表。');
    setSaving(true);
    setError('');
    try {
      const { rule } = await saveBusinessRule(sessionId, { name, definition }, binding);
      setRules(prev => [rule, ...(prev ?? []).filter(r => r.id !== rule.id)]);
      edit(null);
    } catch (err) {
      setError(err instanceof ApiError && err.status === 409 ? err.message : '保存失败，请核对表和口径后重试。');
    } finally {
      setSaving(false);
    }
  }

  async function remove(id: string) {
    setSaving(true);
    setError('');
    try {
      await deleteBusinessRule(sessionId, id);
      setRules(prev => prev?.filter(rule => rule.id !== id) ?? []);
      setRemoving(null);
    } catch {
      setError('删除失败，请重试。');
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="dp-business-rules" aria-label="业务口径记忆">
      <div className="dp-rule-line">
        <h3>业务口径记忆</h3>
        {!editing && <button type="button" className="dp-pill-btn" onClick={() => edit('new')}
          disabled={locked || !rules || !available.length}>
          <Plus size={14} />新增
        </button>}
      </div>
      <p>Agent Loop 单表分析时，提问中出现口径名称才会参考定义。本次明确要求优先。</p>
      <p>跨会话复用要求文件名、工作表、字段结构与导入设置一致。自定义表 ID 也须相同。定义会发送给模型，请勿填写敏感信息。</p>
      {!available.length && <p className="dp-hint-box">请在「数据与示例场景」上传表格并点击「探查结构」，再新增或更换适用表。</p>}
      {!editing && rules?.length === 0 && available.length > 0 && (
        <p className="dp-hint-box">尚未保存口径。可为「平均维修费」约定按工单号去重，并把免费工单计入分母。</p>
      )}
      {error && <div role="alert" className="dp-banner is-error">{error}</div>}
      {!rules && (error
        ? <button type="button" className="dp-pill-btn" onClick={() => setAttempt(a => a + 1)}>重新加载</button>
        : <p role="status">正在加载口径…</p>)}
      {editing ? (
        <form className="dp-rule-card" onSubmit={save}>
          <label>口径名称
            <input autoFocus className="dp-input-small" name="name" required maxLength={48}
              defaultValue={existing?.name} placeholder="例如，平均维修费" disabled={saving} />
          </label>
          <label>计算定义
            <textarea name="definition" className="dp-input-small" required maxLength={256}
              defaultValue={existing?.definition} placeholder="按工单号去重，免费工单计入分母" disabled={saving} />
          </label>
          <label>适用表
            <select className="dp-input-small" value={target} required={!existing}
              disabled={saving} onChange={e => setTarget(e.target.value)}>
              <option value="">{existing ? '保留原绑定' : '请选择一张表'}</option>
              {available.map(d => <option key={d.dataset_id} value={d.dataset_id}>
                {sourceLabel(d.original_name, d.sheet)} · v{d.version} · {d.dataset_id}
              </option>)}
            </select>
          </label>
          {existing && <p>原绑定表为 {sourceLabel(existing.source_name, existing.sheet)}</p>}
          {existing && dataset && (
            <label className="dp-rule-confirm" key={target}>
              <input type="checkbox" required disabled={saving} />
              确认改绑到 {sourceLabel(dataset.original_name, dataset.sheet)}，替换原适用范围
            </label>
          )}
          <div className="dp-rule-line">
            <button type="button" className="dp-pill-btn" disabled={saving} onClick={() => edit(null)}>取消</button>
            <button type="submit" className="dp-pill-btn is-active" disabled={locked}>
              {saving ? '保存中…' : existing ? '保存修改' : '记住口径'}
            </button>
          </div>
        </form>
      ) : rules?.map(rule => {
        const matches = selected && rule.matching_dataset_ids.includes(selected);
        const status = matches ? '当前表适用' : rule.matching_dataset_ids.length ? '已匹配 · 请单选此表' : '未匹配 · 可编辑改绑';
        return (
          <article className="dp-rule-card" key={rule.id}>
            <div className="dp-rule-line">
              <strong>{rule.name}</strong>
              <div>
                <button className="dp-icon-btn" type="button" aria-label={`编辑 ${rule.name}`} title="编辑口径"
                  disabled={locked} onClick={() => edit(rule)}><Pencil size={14} /></button>
                <button className="dp-icon-btn" type="button" aria-label={`删除 ${rule.name}`} title="删除口径"
                  disabled={locked} onClick={() => { setError(''); setRemoving(rule.id); }}><Trash2 size={14} /></button>
              </div>
            </div>
            <div className="dp-rule-definition">{rule.definition}</div>
            <p>{sourceLabel(rule.source_name, rule.sheet)}</p>
            <span className={matches ? 'is-match' : ''}>{status}</span>
            {removing === rule.id && <>
              <p>确认删除这条口径？所有会话都将停止使用它。</p>
              <div className="dp-rule-line">
                <button type="button" className="dp-pill-btn" disabled={saving} onClick={() => setRemoving(null)}>取消</button>
                <button type="button" className="dp-pill-btn dp-rule-remove" disabled={locked}
                  onClick={() => void remove(rule.id)}>确认删除</button>
              </div>
            </>}
          </article>
        );
      })}
    </section>
  );
}
