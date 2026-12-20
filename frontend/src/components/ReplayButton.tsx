import { useId, useRef, useState } from 'react';
import { CirclePlay, X } from 'lucide-react';
import { lectureReplay } from '../lectureReplay';
import InvestigationCard from './InvestigationCard';

export default function ReplayButton() {
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const [open, setOpen] = useState(false);

  return (
    <>
      <button
        type="button"
        className="dp-btn-secondary dp-replay-button"
        aria-haspopup="dialog"
        onClick={() => {
          dialog.current?.showModal();
          setOpen(true);
        }}
      >
        <CirclePlay size={16} />
        实测回放 · 讲座人次归因
      </button>
      <dialog
        className="dp-modal dp-replay"
        ref={dialog}
        aria-labelledby={title}
        onClose={() => setOpen(false)}
      >
        <div className="dp-modal-head">
          <div>
            <h2 className="dp-modal-title" id={title}>实测回放 · 天文馆讲座</h2>
            <p className="dp-modal-sub">合成数据的历史报告 · 本地只读，不上传、不调用模型、不计费</p>
          </div>
          <button type="button" className="dp-icon-btn" aria-label="关闭实测回放" onClick={() => dialog.current?.close()}>
            <X size={18} />
          </button>
        </div>
        {open && (
          <div className="dp-modal-body">
            <p>{lectureReplay.goal}</p>
            <InvestigationCard investigation={lectureReplay} liveEvents={[]} isLiveRunning={false} busy={false} />
          </div>
        )}
      </dialog>
    </>
  );
}
