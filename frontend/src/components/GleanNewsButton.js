import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import { useToast } from '../contexts/ToastContext';

export const GLEAN_NEWS_LABEL = 'Glean news';
export const GLEAN_NEWS_TITLE = "Read the last day of news against this thread, your profile and your intentions";

/**
 * GleanNewsButton - the news glean (NEWS_GLEAN_V1, experimental): reads
 * the last day of articles from public news feeds against the thread at
 * `nodeId`, the user's profile and intentions, and lands on the pending
 * reply, which the thread page polls until its picks arrive. Inside a
 * thread that has a news glean already the same call gleans again.
 *
 * Shown only when the server says the user may glean news
 * (`news_glean_available`: the switch is on, and in this experiment the
 * user is an admin); otherwise it renders nothing. The model is the one a
 * Glean would use: the server picks the glean model set for the user's
 * provider, or `model` when one is given.
 */
const GleanNewsButton = ({ nodeId, model, disabled = false, style }) => {
  const userCtx = useUser();
  const user = userCtx ? userCtx.user : null;
  const navigate = useNavigate();
  const { addToast } = useToast();
  const [loading, setLoading] = useState(false);

  if (!user || !user.news_glean_available || !nodeId) return null;

  const start = () => {
    setLoading(true);
    api.post(`/read/news/from-node/${nodeId}`, { model: model || undefined })
      .then((response) => {
        const { llm_node_id, prompt_node_id } = response.data;
        navigate(`/node/${llm_node_id || prompt_node_id}`);
      })
      .catch((err) => {
        setLoading(false);
        if (err?.response?.status === 402) return;
        addToast(err?.response?.data?.error || 'Could not start the news glean.', 6000);
      });
  };

  return (
    <button
      type="button"
      onClick={start}
      disabled={disabled || loading}
      title={GLEAN_NEWS_TITLE}
      style={style}
    >
      {loading ? 'Starting…' : GLEAN_NEWS_LABEL}
    </button>
  );
};

export default GleanNewsButton;
