import React, { useState } from 'react';
import api from '../../api';
import Switch from '../Switch';
import { useUser } from '../../contexts/UserContext';
import { MATCHING } from '../../utils/intentionsPage';
import './intentions.css';

/**
 * Taking part in Introductions, on or off (docs/INTRODUCTIONS.md, "Taking
 * part"). Off until the person turns it on. The same switch stands at the
 * top of the Intentions page and in Settings (*settings*, with that page's
 * *width*, label and note styles).
 */
export default function MatchingSwitch({ settings = false, width = '100%', nameStyle, noteStyle }) {
  const { user, setUser } = useUser() || {};
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  if (!user || !user.introductions_available) return null;

  const on = !!user.intention_matching;
  const aiOff = user.default_ai_usage === 'none';
  const save = async (value) => {
    setSaving(true);
    setError('');
    try {
      const res = await api.put('/dashboard/user', { intention_matching: value });
      if (res.data.user) setUser(res.data.user);
    } catch (err) {
      const data = err.response && err.response.data;
      setError((data && data.code && data.error) || MATCHING.failed);
    } finally {
      setSaving(false);
    }
  };

  let note = on ? MATCHING.on : MATCHING.off;
  if (aiOff) note = MATCHING.aiOff;
  return (
    <div className={settings ? undefined : 'own-matching'}>
      <Switch checked={on} disabled={saving || (aiOff && !on)} dimmed={aiOff && !on}
        labelFirst width={width} onChange={save}>
        <span className={settings ? undefined : 'own-matching-name'} style={nameStyle}>{MATCHING.label}</span>
      </Switch>
      <p className={settings ? undefined : 'own-matching-note'} style={noteStyle}>{note}</p>
      {error && <p className="own-error" role="alert">{error}</p>}
    </div>
  );
}
