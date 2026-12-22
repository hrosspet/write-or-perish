import React, { useState } from 'react';
import NodeFormModal from '../components/NodeFormModal';
import { refusalText } from './alchemy';

/**
 * One question before something ends or is deleted: what happens, the
 * button that does it, and the way back. A refusal stays in the dialog.
 */
export default function AlchemyDialog({ title, children, action, failed, onConfirm, onClose, keep }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const confirm = async () => {
    setBusy(true);
    setError('');
    try {
      await onConfirm();
    } catch (err) {
      setError(refusalText(err, failed));
      setBusy(false);
    }
  };
  return (
    <NodeFormModal title={title} onClose={busy ? () => {} : onClose} width="440px">
      <div className="alchemy-dialog">
        {children}
        {error && <p role="alert" className="alchemy-problem">{error}</p>}
        <div className="alchemy-buttons">
          <button type="button" className="alchemy-button" onClick={confirm} disabled={busy}>
            {busy ? 'One moment…' : action}
          </button>
          <button type="button" className="alchemy-button alchemy-button-plain" onClick={onClose} disabled={busy}>
            {keep}
          </button>
        </div>
      </div>
    </NodeFormModal>
  );
}
