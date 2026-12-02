import React from 'react';
import { Link } from 'react-router-dom';
import { useTrustAssistantMaintenance } from '@/context/TrustAssistantMaintenanceContext';

/**
 * AskTrustAssistantLink -- the one gated deep link into Trust Assistant.
 *
 * Renders a normal <Link to="/trust-assistant?prompt=..."> in normal mode.
 * While Trust Assistant is under maintenance (utils/taMaintenance.js) it
 * renders a grayed-out, non-navigating span carrying the maintenance
 * message as its tooltip -- no new chat sessions can start from any
 * surface that routes its "Ask AI" CTA through this component.
 *
 * Props:
 *   to       -- full target path (wins over prompt when both given)
 *   prompt   -- raw prompt string; encoded into /trust-assistant?prompt=
 *   className/title/children/data-testid -- passthrough
 */
const AskTrustAssistantLink = ({ to, prompt, className = '', title, children, ...rest }) => {
  const { maintenance, message } = useTrustAssistantMaintenance();
  const href = to || (prompt != null
    ? `/trust-assistant?prompt=${encodeURIComponent(prompt)}`
    : '/trust-assistant');

  if (maintenance) {
    return (
      <span
        className={`${className} opacity-50 cursor-not-allowed select-none`}
        title={message}
        aria-disabled="true"
        role="link"
        data-ta-maintenance="true"
        {...rest}
      >
        {children}
      </span>
    );
  }

  return (
    <Link to={href} className={className} title={title} {...rest}>
      {children}
    </Link>
  );
};

export default AskTrustAssistantLink;
