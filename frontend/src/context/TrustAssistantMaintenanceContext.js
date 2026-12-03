import React, { createContext, useContext, useEffect, useState } from 'react';
import {
  fetchTaMaintenance,
  getTaMaintenance,
  subscribeTaMaintenance,
  TA_FALLBACK_MESSAGE,
} from '@/utils/taMaintenance';

/**
 * TrustAssistantMaintenanceContext (owner decision 2026-12-02).
 *
 * Mount <TrustAssistantMaintenanceProvider> once near the root (App.js,
 * above PageHelpProvider) so every Trust Assistant entry point shares a
 * single GET /api/config/public fetch (see utils/taMaintenance.js for the
 * contract and the documented fallback policy).
 *
 * `resolved` becomes true once the config fetch has settled (success OR
 * failure). Entry points that must never race the fetch (deep-link auto
 * sends) wait for it; failure resolves to maintenance=false, so the wait
 * is bounded by the fetch itself.
 *
 * Safe default when no provider is mounted: { maintenance: false,
 * resolved: true } -- isolated component renders and existing tests keep
 * current behavior.
 */
const TrustAssistantMaintenanceContext = createContext({
  maintenance: false,
  message: '',
  resolved: true,
});

export const TrustAssistantMaintenanceProvider = ({ children }) => {
  const [state, setState] = useState(getTaMaintenance);

  useEffect(() => {
    const unsubscribe = subscribeTaMaintenance(setState);
    fetchTaMaintenance();
    return unsubscribe;
  }, []);

  return (
    <TrustAssistantMaintenanceContext.Provider
      value={{
        maintenance: state.maintenance,
        // Server message wins; fallback copy when the endpoint sends none.
        message: state.maintenance ? (state.message || TA_FALLBACK_MESSAGE) : '',
        resolved: state.resolved,
      }}
    >
      {children}
    </TrustAssistantMaintenanceContext.Provider>
  );
};

export const useTrustAssistantMaintenance = () => useContext(TrustAssistantMaintenanceContext);

export default TrustAssistantMaintenanceContext;
