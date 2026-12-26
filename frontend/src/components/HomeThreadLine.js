import React from 'react';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import { lineOnHomeRequest, wroteToYou } from '../utils/circles';
import HomeLine from './HomeLine';

const load = () => lineOnHomeRequest(api);
const say = (line) => ({ text: wroteToYou(line.username), to: `/node/${line.node_id}`, open: 'Open' });

// One line on Home when the other person wrote in a thread of two (one
// that Loore opened), until the thread has been opened. No count, and
// nothing for an ordinary shared entry. *onLine*, *style*: see HomeLine.
export default function HomeThreadLine({ onLine, style }) {
  const { user } = useUser();
  return <HomeLine on={!!user?.circles_enabled} load={load} say={say} testId="home-thread-line" onLine={onLine} style={style} />;
}
