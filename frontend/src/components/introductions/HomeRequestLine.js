import React from 'react';
import api from '../../api';
import { useUser } from '../../contexts/UserContext';
import { ELSEWHERE as TEXT, introductionPath } from '../../utils/introductionsPlace';
import HomeLine from '../HomeLine';

const load = () => api.get('/introductions/line-on-home');
const say = ({ people, id, name, until }) => ({
  text: people === 1 ? TEXT.waits(name, until) : TEXT.peopleWait(people),
  to: people === 1 ? introductionPath(id) : '/introductions',
  open: TEXT.openRequest,
});

// One line on Home while somebody waits for the person's answer to an
// introduction, until it is answered or its time is over. The notice tells
// of a request once; this is what is left of it afterwards. *onLine*,
// *style*: see HomeLine.
export default function HomeRequestLine({ onLine, style }) {
  const { user } = useUser();
  return <HomeLine on={!!user?.introductions_available} load={load} say={say} testId="home-request-line" onLine={onLine} style={style} />;
}
