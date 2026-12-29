import React from 'react';
import ProposalInline from '../components/ProposalInline';
import { ApprovalItems, approvalReason } from '../components/ToolApprovalDialog';
import './call.css';

/**
 * What a live conversation changes (docs/LIVE-CALL.md, "Changes during the
 * conversation"): a line for each text Loore is changing, the changes that
 * wait for the person because of text others wrote, and the living proposals
 * as they look everywhere. They stay here over the next exchanges, which can
 * change them.
 *   held       hooks/useCallChanges
 *   approvals  hooks/useToolApprovals, or null where its dialog is shown
 *   onError(message, ms)
 */
export default function CallChanges({ held, approvals = null, onError }) {
  const waiting = approvals ? approvals.pending : [];
  if (!held.proposals.length && !held.changes.length && !waiting.length) return null;
  return (
    <section className="call-changes" aria-label="Changes">
      {/* It keeps the room of one line, so that nothing below it moves. */}
      <div className="call-lines">
        {held.changes.map(({ kind, state, text }) => (
          <p key={kind} className="call-change" data-state={state}>{text}</p>
        ))}
      </div>
      {waiting.length > 0 && (
        <div className="call-approvals">
          <p className="call-change">
            {approvalReason([...new Set(waiting.flatMap((item) => item.kinds || []))])}
          </p>
          <ApprovalItems items={waiting} busy={approvals.busy} errors={approvals.errors}
            onDecide={(item, approve) => approvals.decide(item, approve, () => held.look())} />
        </div>
      )}
      {held.proposals.map((proposal) => (
        <div key={proposal.node_id} className="call-proposal">
          <ProposalInline
            size="roomy"
            kinds={proposal.kinds}
            content={proposal.content}
            nodeId={proposal.node_id}
            toolCallsMeta={proposal.tool_calls_meta}
            onContentChange={(text) => held.edit(proposal.node_id, text)}
            onApplied={() => held.look()}
            onError={onError}
          />
        </div>
      ))}
    </section>
  );
}
