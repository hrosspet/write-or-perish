import React from 'react';
import { Link } from 'react-router-dom';
import { formatLongDate } from '../utils/date';
import { Folded } from './AlchemyPair';

/** The threads of a walk's meetings, folded. */
export default function EarlierMeetings({ meetings }) {
  if (meetings.length === 0) return null;
  return (
    <Folded title="Earlier sessions">
      <ul className="alchemy-list">
        {meetings.map((meeting) => (
          <li key={meeting.node_id} className="alchemy-meeting">
            <Link to={`/node/${meeting.node_id}`} className="alchemy-link">
              {meeting.title || 'A session'}
            </Link>
            <span>{formatLongDate(meeting.at)}</span>
          </li>
        ))}
      </ul>
    </Folded>
  );
}
