import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { fetchWithAuth } from '@/utils/api';
import { 
  Shield,
  ArrowUpDown,
  Calendar,
  FileText,
  DollarSign,
  Wallet,
  CheckCircle2,
  Circle,
  TrendingUp,
  TrendingDown,
  AlertCircle,
  AlertTriangle,
  RefreshCw,
  Package,
  ArrowRight,
  ShieldAlert
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import PageHeader from '@/components/PageHeader';
import EducationalPanel from '@/components/EducationalPanel';
import { toast } from 'sonner';
import { showError } from '../utils/errors';
import { format, parseISO, subDays } from 'date-fns';
import { safeFormatDate } from '@/utils/safeDate';
import useTrustScopedRequest from '@/hooks/useTrustScopedRequest';

export default function GovernancePage() {
  const { selectedTrust } = useAuth();
  const [governance, setGovernance] = useState(null);
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(true);
  const [showAdvancedCriteria, setShowAdvancedCriteria] = useState(false);
  // One guard for the trust-scoped loaders below. This page stays mounted
  // while the user switches trusts, so a response for trust A can otherwise
  // land after the switch and paint A's score/history/risk findings under
  // trust B's name with no error shown. (P2a multi-trust record integrity.)
  const beginRequest = useTrustScopedRequest(selectedTrust?.trust_id);

  useEffect(() => {
    if (selectedTrust) {
      loadGovernanceData();
    }
  }, [selectedTrust]);

  const loadGovernanceData = async () => {
    if (!selectedTrust) {
      setLoading(false);
      return;
    }
    const isCurrent = beginRequest('governance');
    
    setLoading(true);
    try {
      const [govResponse, histResponse] = await Promise.all([
        fetchWithAuth(`/governance/${selectedTrust.trust_id}`),
        fetchWithAuth(`/governance/${selectedTrust.trust_id}/history?days=30`)
      ]);
      if (!isCurrent()) return;
      
      if (govResponse.ok) {
        const data = await govResponse.json();
        if (!isCurrent()) return;
        setGovernance(data);
      }
      if (histResponse.ok) {
        const data = await histResponse.json();
        if (!isCurrent()) return;
        setHistory(data.history || []);
      }
    } catch (error) {
      if (!isCurrent()) return;
      console.error('Failed to load governance data:', error);
    } finally {
      if (isCurrent()) setLoading(false);
    }
  };

  // Dismiss a risk finding. The backend records it under the 'risk:<type>'
  // key and stops applying the penalty — the row disappears and the penalty
  // total updates on the reload below.
  const dismissRisk = async (riskType) => {
    if (!selectedTrust) return;
    try {
      const response = await fetchWithAuth('/insights/dismiss', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          trust_id: selectedTrust.trust_id,
          criterion_name: `risk:${riskType}`
        })
      });
      if (response.ok) {
        toast.success('Recommendation dismissed');
        await loadGovernanceData();
      } else {
        const data = await response.json();
        showError(toast, new Error(data.detail || 'Failed to dismiss'), { operation: 'dismiss', page: 'Governance' });
      }
    } catch (error) {
      console.error('Failed to dismiss risk finding:', error);
      showError(toast, error, { operation: 'dismiss', page: 'Governance' });
    }
  };

  // Resolve a client-computed risk finding (Day-0 audit). These findings are
  // computed on the fly with no DB row, so the old Resolve only flipped UI
  // state. Now it persists a reviewed marker server-side, writes a
  // member-visible activity receipt, and shows the receipt to the member.
  const resolveRisk = async (risk) => {
    if (!selectedTrust) return;
    try {
      const response = await fetchWithAuth('/insights/resolve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          trust_id: selectedTrust.trust_id,
          criterion_name: `risk:${risk.type}`,
          alert_title: risk.title,
        })
      });
      const data = await response.json();
      if (response.ok) {
        toast.success(data.receipt || 'resolved — reviewed, no action taken');
        await loadGovernanceData();
      } else {
        showError(toast, new Error(data.detail || 'Failed to resolve'), { operation: 'resolve', page: 'Governance' });
      }
    } catch (error) {
      console.error('Failed to resolve risk finding:', error);
      showError(toast, error, { operation: 'resolve', page: 'Governance' });
    }
  };

  // Mark a prompt/risk finding as not applicable, recording the reason for analytics.
  const markNotApplicable = async (risk, reasonCode = 'does_not_apply_to_trust_type') => {
    if (!selectedTrust) return;
    try {
      const response = await fetchWithAuth('/insights/why-not-applicable', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          trust_id: selectedTrust.trust_id,
          criterion_name: `risk:${risk.type}`,
          reason_code: reasonCode,
        })
      });
      const data = await response.json();
      if (response.ok) {
        toast.success('Marked as not applicable');
        await loadGovernanceData();
      } else {
        showError(toast, new Error(data.detail || 'Failed to mark not applicable'), { operation: 'na', page: 'Governance' });
      }
    } catch (error) {
      console.error('Failed to mark not applicable:', error);
      showError(toast, error, { operation: 'na', page: 'Governance' });
    }
  };

  const getScoreColor = (score) => {
    if (score >= 85) return 'text-success';
    if (score >= 65) return 'text-warning';
    return 'text-error';
  };

  const getScoreBgColor = (score) => {
    if (score >= 85) return 'bg-success';
    if (score >= 65) return 'bg-warning';
    return 'bg-error';
  };

  const getCriterionIcon = (name) => {
    switch (name) {
      case 'Quarterly Minutes': return <FileText className="w-5 h-5" />;
      case 'Task Compliance': return <Calendar className="w-5 h-5" />;
      case 'Compensation Alignment': return <Wallet className="w-5 h-5" />;
      case 'Distribution Documentation': return <DollarSign className="w-5 h-5" />;
      case 'Annual Review': return <TrendingUp className="w-5 h-5" />;
      case 'Asset Valuation Freshness': return <Package className="w-5 h-5" />;
      default: return <Shield className="w-5 h-5" />;
    }
  };

  const formatDate = (dateString) => {
    try {
      return format(parseISO(dateString), 'MMM d');
    } catch {
      return dateString;
    }
  };

  // Calculate chart dimensions
  const chartHeight = 120;
  const chartWidth = 100;
  const maxScore = governance?.max_score || 100;

  // Generate chart points (clamp to chart box: bonus scores can exceed max)
  const getChartPoints = () => {
    if (history.length === 0) return '';
    
    const points = history.map((item, index) => {
      const x = (index / (history.length - 1 || 1)) * chartWidth;
      const y = chartHeight - Math.min(1, item.score / maxScore) * chartHeight;
      return `${x},${y}`;
    });
    
    return points.join(' ');
  };

  const getChartArea = () => {
    if (history.length === 0) return '';
    
    const points = history.map((item, index) => {
      const x = (index / (history.length - 1 || 1)) * chartWidth;
      const y = chartHeight - Math.min(1, item.score / maxScore) * chartHeight;
      return `${x},${y}`;
    });
    
    return `0,${chartHeight} ${points.join(' ')} ${chartWidth},${chartHeight}`;
  };

  // Calculate trend
  const getTrend = () => {
    if (history.length < 2) return { direction: 'stable', change: 0 };
    const first = history[0].score;
    const last = history[history.length - 1].score;
    const change = last - first;
    return {
      direction: change > 0 ? 'up' : change < 0 ? 'down' : 'stable',
      change: Math.abs(change)
    };
  };

  const trend = getTrend();

  return (
    <div data-testid="governance-page">
        {/* Page Header (shared component) */}
        <PageHeader
          title="Trust Health"
          subtitle="Assess trust health across 8 criteria — track defensibility, compliance, and overall governance quality"
          actions={
            <Button
              onClick={loadGovernanceData}
              variant="outline"
              className="btn-secondary"
              data-testid="refresh-score-btn"
            >
              <RefreshCw className="w-4 h-4 mr-2" />
              Refresh
            </Button>
          }
          help={{
            items: [
              { text: 'Assess trust health across 8 criteria including defensibility and compliance' },
              { text: 'Track your trust governance quality score over time' },
              { text: 'Identify areas that need attention to improve your trust health' },
            ],
            taPrompt: 'Walk me through the Trust Health page and how to interpret my scores',
          }}
        />

          {loading ? (
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
              <div className="lg:col-span-2 card-trust">
                <div className="skeleton h-48 w-full"></div>
              </div>
              <div className="card-trust">
                <div className="skeleton h-48 w-full"></div>
              </div>
            </div>
          ) : (
            <>
              {/* Score Overview + Chart */}
              <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 mb-8">
                {/* Main Score */}
                <div className="lg:col-span-2 card-trust corner-mark">
                  <div className="flex flex-col md:flex-row items-center gap-8">
                    {/* Score Circle */}
                    <div className="text-center">
                      <div className="score-circle">
                        <span className={`score-indicator ${getScoreColor(governance?.total_score || 0)}`}>
                          {governance?.total_score || 0}
                        </span>
                        <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground mt-1">
                          / 100
                        </span>
                      </div>
                      <div className="mt-4 flex items-center justify-center gap-2">
                        {trend.direction === 'up' ? (
                          <TrendingUp className="w-4 h-4 text-success" />
                        ) : trend.direction === 'down' ? (
                          <TrendingDown className="w-4 h-4 text-error" />
                        ) : null}
                        <span className={`font-mono text-sm ${
                          trend.direction === 'up' ? 'text-success' : 
                          trend.direction === 'down' ? 'text-error' : 'text-muted-foreground'
                        }`}>
                          {trend.direction === 'stable' ? 'Stable' : 
                           `${trend.direction === 'up' ? '+' : '-'}${trend.change} pts (30d)`}
                        </span>
                      </div>
                      {governance?.risk_penalty < 0 && (
                        <div className="text-xs text-muted-foreground mt-2 text-center">
                          Governance: {governance?.base_score}/{governance?.applicable_max || governance?.max_score || 100}
                          {governance?.has_critical_risk && (
                            <span className="text-error font-medium block mt-1">
                              Critical risk found, score capped at 50
                            </span>
                          )}
                        </div>
                      )}
                    </div>

                    {/* Criteria List */}
                    <div className="flex-1 w-full">
                      <h3 className="font-serif text-lg text-navy mb-4">Governance Score</h3>
                      <div className="space-y-3">
                        {(() => {
                          const criteria = governance?.criteria || [];
                          const excludedCriteria = criteria.filter((criterion) => criterion.no_data || criterion.not_applicable);
                          const visibleCriteria = showAdvancedCriteria
                            ? criteria
                            : criteria.filter((criterion) => !criterion.no_data && !criterion.not_applicable);
                          return (
                            <div className="space-y-3">
                              {excludedCriteria.length > 0 && (
                                <div className="flex flex-wrap items-center justify-between gap-2 pb-1">
                                  <p className="text-xs text-muted-foreground">
                                    {excludedCriteria.length} scoring rules not applicable to this trust are excluded.
                                  </p>
                                  <button
                                    type="button"
                                    onClick={() => setShowAdvancedCriteria((visible) => !visible)}
                                    className="text-xs font-mono uppercase tracking-wider text-navy hover:underline"
                                    aria-expanded={showAdvancedCriteria}
                                    data-testid="advanced-criteria-toggle"
                                  >
                                    {showAdvancedCriteria ? 'Hide advanced view' : 'Advanced view'}
                                  </button>
                                </div>
                              )}
                              {visibleCriteria.map((criterion) => {
                                const isExcluded = criterion.no_data || criterion.not_applicable;
                                return (
                                  <div
                                    key={criterion.name}
                                    className={`flex items-center justify-between p-3 border ${isExcluded ? 'opacity-60 border-navy/10 bg-muted/20' : criterion.achieved ? 'border-success/30 bg-success/5' : 'border-navy/10'}`}
                                    data-testid={`governance-criterion-${criterion.name}`}
                                  >
                                    <div className="flex items-center gap-3">
                                      {criterion.achieved ? (
                                        <CheckCircle2 className="w-5 h-5 text-success" />
                                      ) : (
                                        <Circle className="w-5 h-5 text-navy/30" />
                                      )}
                                      <div className={`w-8 h-8 flex items-center justify-center ${criterion.achieved ? 'bg-success/20 text-success' : 'bg-navy/10 text-navy/50'}`}>
                                        {getCriterionIcon(criterion.name)}
                                      </div>
                                      <div>
                                        <p className={`font-medium text-sm ${criterion.achieved ? 'text-navy' : 'text-muted-foreground'}`}>
                                          {criterion.name}
                                        </p>
                                        <p className="text-xs text-muted-foreground">{criterion.description}</p>
                                        {criterion.not_applicable && (
                                          <p className="text-xs text-muted-foreground mt-1">Not applicable to this trust type</p>
                                        )}
                                      </div>
                                    </div>
                                    {criterion.not_applicable ? (
                                      <span className="text-xs font-mono text-muted-foreground">Excluded</span>
                                    ) : (
                                      <span className={`font-mono text-lg ${criterion.achieved ? 'text-success' : 'text-muted-foreground'}`}>
                                        {criterion.points}/{criterion.max_points}
                                      </span>
                                    )}
                                  </div>
                                );
                              })}
                            </div>
                          );
                        })()}
                      </div>
                    </div>
                  </div>
                </div>

                {/* Historical Chart */}
                <div className="card-trust">
                  <h3 className="font-serif text-lg text-navy mb-4">30-Day Trend</h3>
                  
                  {history.length === 0 ? (
                    <div className="text-center py-8">
                      <TrendingUp className="w-8 h-8 text-navy/30 mx-auto mb-2" />
                      <p className="text-sm text-muted-foreground">No historical data yet</p>
                      <p className="text-xs text-muted-foreground mt-1">Check back after a few days</p>
                    </div>
                  ) : (
                    <>
                      <div className="relative h-32 mb-4" data-testid="health-chart">
                        <svg viewBox={`0 0 ${chartWidth} ${chartHeight}`} className="w-full h-full" preserveAspectRatio="none">
                          {/* Grid lines */}
                          <line x1="0" y1={chartHeight * 0.2} x2={chartWidth} y2={chartHeight * 0.2} stroke="#e5e7eb" strokeWidth="0.5" />
                          <line x1="0" y1={chartHeight * 0.4} x2={chartWidth} y2={chartHeight * 0.4} stroke="#e5e7eb" strokeWidth="0.5" />
                          <line x1="0" y1={chartHeight * 0.6} x2={chartWidth} y2={chartHeight * 0.6} stroke="#e5e7eb" strokeWidth="0.5" />
                          <line x1="0" y1={chartHeight * 0.8} x2={chartWidth} y2={chartHeight * 0.8} stroke="#e5e7eb" strokeWidth="0.5" />
                          
                          {/* Area fill */}
                          <polygon 
                            points={getChartArea()} 
                            fill="url(#gradient)" 
                            opacity="0.3"
                          />
                          
                          {/* Line */}
                          <polyline 
                            points={getChartPoints()} 
                            fill="none" 
                            stroke="#010079" 
                            strokeWidth="2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          />
                          
                          {/* Gradient definition */}
                          <defs>
                            <linearGradient id="gradient" x1="0%" y1="0%" x2="0%" y2="100%">
                              <stop offset="0%" stopColor="#010079" stopOpacity="0.3" />
                              <stop offset="100%" stopColor="#010079" stopOpacity="0" />
                            </linearGradient>
                          </defs>
                          
                          {/* Data points */}
                          {history.map((item, index) => {
                            const x = (index / (history.length - 1 || 1)) * chartWidth;
                            const y = chartHeight - (item.score / maxScore) * chartHeight;
                            return (
                              <circle 
                                key={index}
                                cx={x} 
                                cy={y} 
                                r="3" 
                                fill="#010079"
                              />
                            );
                          })}
                        </svg>
                      </div>
                      
                      {/* Date labels */}
                      <div className="flex justify-between text-xs text-muted-foreground font-mono">
                        {history.length > 0 && (
                          <>
                            <span>{formatDate(history[0]?.date)}</span>
                            {history.length > 2 && <span>{formatDate(history[Math.floor(history.length / 2)]?.date)}</span>}
                            <span>{formatDate(history[history.length - 1]?.date)}</span>
                          </>
                        )}
                      </div>
                      
                      {/* Score labels */}
                      {/* Wave-3 point scale: the criteria weights total 100, so
                          max_score is 100. The old "115" label predated even the
                          v4 scale and did not match the chart's maxScore. */}
                      <div className="absolute right-2 top-8 text-[10px] text-muted-foreground font-mono flex flex-col justify-between h-32">
                        <span>{maxScore}</span>
                        <span>{Math.round(maxScore * 0.6)}</span>
                        <span>0</span>
                      </div>
                    </>
                  )}
                </div>
              </div>

              {/* Risk Overview */}
              {governance?.criteria && (() => {
                const atRisk = governance.criteria.filter(c => !c.achieved && !c.no_data && !c.not_applicable);
                const missingPoints = governance.criteria.reduce((sum, c) => (
                  c.no_data || c.not_applicable
                    ? sum
                    : sum + ((c.max_points || 15) - c.points)
                ), 0);
                const criticalCount = atRisk.filter(c => c.points === 0).length;
                const partialCount = atRisk.filter(c => c.points > 0 && c.points < (c.max_points || 15)).length;

                if (atRisk.length === 0) {
                  return (
                    <div className="card-trust mb-8 border-l-4 border-l-success">
                      <div className="flex items-center gap-3 p-4">
                        <CheckCircle2 className="w-6 h-6 text-success flex-shrink-0" />
                        <div>
                          <h3 className="font-serif text-lg text-navy">Risk Overview</h3>
                          <p className="text-sm text-success">
                            All applicable criteria are met. Your trust is in good standing across the rules that apply.
                          </p>
                        </div>
                      </div>
                    </div>
                  );
                }

                return (
                  <div className="card-trust mb-8" data-testid="risk-overview">
                    <div className="flex items-center justify-between mb-4">
                      <div className="flex items-center gap-3">
                        <div className="w-10 h-10 bg-error/10 flex items-center justify-center">
                          <ShieldAlert className="w-5 h-5 text-error" />
                        </div>
                        <div>
                          <h3 className="font-serif text-lg text-navy">Risk Overview</h3>
                          <p className="text-sm text-muted-foreground">
                            {missingPoints} points missing across {atRisk.length} area{atRisk.length !== 1 ? 's' : ''}
                          </p>
                        </div>
                      </div>
                      <div className="flex items-center gap-4">
                        {criticalCount > 0 && (
                          <div className="text-center">
                            <p className="font-mono text-2xl text-error">{criticalCount}</p>
                            <p className="text-xs text-muted-foreground uppercase tracking-wider">Critical</p>
                          </div>
                        )}
                        {partialCount > 0 && (
                          <div className="text-center">
                            <p className="font-mono text-2xl text-warning">{partialCount}</p>
                            <p className="text-xs text-muted-foreground uppercase tracking-wider">Partial</p>
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="space-y-2">
                      {atRisk
                        .sort((a, b) => ((b.max_points || 15) - b.points) - ((a.max_points || 15) - a.points))
                        .map((criterion, index) => {
                          const pointsLost = (criterion.max_points || 15) - criterion.points;
                          const isCritical = criterion.points === 0;
                          return (
                            <div
                              key={index}
                              className={`flex items-center justify-between p-3 border ${
                                isCritical ? 'border-error/20 bg-error/5' : 'border-warning/20 bg-warning/5'
                              }`}
                            >
                              <div className="flex items-center gap-3">
                                {isCritical ? (
                                  <AlertCircle className="w-5 h-5 text-error flex-shrink-0" />
                                ) : (
                                  <AlertTriangle className="w-5 h-5 text-warning flex-shrink-0" />
                                )}
                                <div>
                                  <p className={`font-medium text-sm ${isCritical ? 'text-navy' : 'text-navy'}`}>
                                    {criterion.name}
                                  </p>
                                  <p className="text-xs text-muted-foreground">{criterion.description}</p>
                                </div>
                              </div>
                              <div className="flex items-center gap-3 flex-shrink-0">
                                <span className={`font-mono text-sm ${isCritical ? 'text-error' : 'text-warning'}`}>
                                  -{pointsLost} pts
                                </span>
                                <span className="font-mono text-xs text-muted-foreground">
                                  {criterion.points}/{criterion.max_points || 15}
                                </span>
                              </div>
                            </div>
                          );
                        })}
                    </div>

                    <div className="mt-4 pt-4 border-t border-navy/10">
                      <Link
                        to="/risk"
                        className="text-navy hover:text-navy/70 font-mono text-xs uppercase tracking-widest flex items-center gap-1"
                      >
                        View Full Risk Dashboard <ArrowRight className="w-3 h-3" />
                      </Link>
                    </div>
                  </div>
                );
              })()}

              {/* Areas Needing Attention (Risk Findings) */}
              {governance?.risk_findings?.length > 0 && (
                <div className="card-trust mb-8" data-testid="risk-findings-section">
                  <div className="flex items-center justify-between mb-4">
                    <div className="flex items-center gap-3">
                      <div className="w-10 h-10 bg-error/10 flex items-center justify-center">
                        <ShieldAlert className="w-5 h-5 text-error" />
                      </div>
                      <div>
                        <h3 className="font-serif text-lg text-navy">Areas Needing Attention</h3>
                        <p className="text-sm text-muted-foreground">
                          These items from your Risk Dashboard are affecting your score.
                          Resolve them to recover points.
                        </p>
                      </div>
                    </div>
                    <div className="text-right">
                      <p className="font-mono text-lg text-error">{governance.risk_penalty}</p>
                      <p className="text-xs text-muted-foreground uppercase tracking-wider">Penalty</p>
                    </div>
                  </div>

                  <div className="space-y-2">
                    {governance.risk_findings
                      .sort((a, b) => {
                        const sevOrder = { critical: 0, high: 1, medium: 2, low: 3 };
                        return (sevOrder[a.severity] ?? 4) - (sevOrder[b.severity] ?? 4);
                      })
                      .map((risk, i) => (
                      <div
                        key={i}
                        className={`flex items-center justify-between p-3 border ${
                          risk.severity === 'critical' ? 'border-error/20 bg-error/5' :
                          risk.severity === 'high' ? 'border-error/10 bg-error/5' :
                          risk.severity === 'medium' ? 'border-warning/20 bg-warning/5' :
                          'border-navy/10'
                        }`}
                        data-testid={`risk-finding-${i}`}
                      >
                        <div className="flex items-center gap-3">
                          <span className={`text-lg font-mono ${
                            risk.severity === 'critical' ? 'text-error' :
                            risk.severity === 'high' ? 'text-error' :
                            risk.severity === 'medium' ? 'text-warning' :
                            'text-muted-foreground'
                          }`}>
                            {risk.severity === 'critical' || risk.severity === 'high' ? '!' : '\u2022'}
                          </span>
                          <div>
                            <p className="text-sm text-navy font-medium">{risk.title}</p>
                            <p className="text-xs text-muted-foreground">{risk.detail}</p>
                          </div>
                        </div>
                        <div className="flex items-center gap-3 flex-shrink-0">
                          <span className="font-mono text-xs text-error">
                            {risk.penalty || 0} pts
                          </span>
                          <button
                            type="button"
                            onClick={() => resolveRisk(risk)}
                            className="text-gold text-sm hover:underline font-mono uppercase tracking-wider"
                            data-testid={`resolve-risk-${risk.type}`}
                          >
                            Resolve
                          </button>
                          <button
                            type="button"
                            onClick={() => dismissRisk(risk.type)}
                            className="text-muted-foreground hover:text-navy text-sm font-mono uppercase tracking-wider"
                            data-testid={`dismiss-risk-${risk.type}`}
                          >
                            Dismiss
                          </button>
                          <button
                            type="button"
                            onClick={() => markNotApplicable(risk, 'does_not_apply_to_trust_type')}
                            className="text-muted-foreground hover:text-warning text-sm font-mono uppercase tracking-wider"
                            data-testid={`na-risk-${risk.type}`}
                          >
                            N/A
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>

                  <div className="mt-4 pt-4 border-t border-navy/10">
                    <Link
                      to="/risk"
                      className="text-navy hover:text-navy/70 font-mono text-xs uppercase tracking-widest flex items-center gap-1"
                    >
                      View Full Risk Dashboard <ArrowRight className="w-3 h-3" />
                    </Link>
                  </div>
                </div>
              )}

              {/* Scoring Guide */}
              <div className="card-trust">
                <h3 className="font-serif text-xl text-navy mb-6">How Scoring Works</h3>
                
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                  <div className="p-4 border border-navy/10">
                    <div className="flex items-center gap-2 mb-2">
                      <FileText className="w-5 h-5 text-navy" />
                      <h4 className="font-medium text-sm">Quarterly Minutes</h4>
                    </div>
                    <p className="text-xs text-muted-foreground mb-2">
                      Record the quarter&rsquo;s trustee decisions — TrustOffice drafts it from your records
                    </p>
                    <span className="badge-trust">15 points</span>
                  </div>

                  <div className="p-4 border border-navy/10">
                    <div className="flex items-center gap-2 mb-2">
                      <Calendar className="w-5 h-5 text-navy" />
                      <h4 className="font-medium text-sm">Task Compliance</h4>
                    </div>
                    <p className="text-xs text-muted-foreground mb-2">
                      Complete governance tasks before due dates
                    </p>
                    <span className="badge-trust">15 points</span>
                  </div>

                  <div className="p-4 border border-navy/10">
                    <div className="flex items-center gap-2 mb-2">
                      <Wallet className="w-5 h-5 text-navy" />
                      <h4 className="font-medium text-sm">Compensation</h4>
                    </div>
                    <p className="text-xs text-muted-foreground mb-2">
                      Stay within approved plan amounts
                    </p>
                    <span className="badge-trust">15 points</span>
                  </div>

                  <div className="p-4 border border-navy/10">
                    <div className="flex items-center gap-2 mb-2">
                      <DollarSign className="w-5 h-5 text-navy" />
                      <h4 className="font-medium text-sm">Distributions</h4>
                    </div>
                    <p className="text-xs text-muted-foreground mb-2">
                      Log and fully document distributions
                    </p>
                    <span className="badge-trust">15 points</span>
                  </div>

                  <div className="p-4 border border-navy/10">
                    <div className="flex items-center gap-2 mb-2">
                      <TrendingUp className="w-5 h-5 text-navy" />
                      <h4 className="font-medium text-sm">Annual Review</h4>
                    </div>
                    <p className="text-xs text-muted-foreground mb-2">
                      Year-end review of the trust&rsquo;s actions and full asset picture — run it once most assets are on Schedule A
                    </p>
                    <span className="badge-trust">15 points</span>
                  </div>

                  <div className="p-4 border border-navy/10">
                    <div className="flex items-center gap-2 mb-2">
                      <Package className="w-5 h-5 text-navy" />
                      <h4 className="font-medium text-sm">Asset Valuation Freshness</h4>
                    </div>
                    <p className="text-xs text-muted-foreground mb-2">
                      Keep Trust Assets valuations current (within 12 months)
                    </p>
                    <span className="badge-trust">15 points</span>
                  </div>

                  <div className="p-4 border border-navy/10">
                    <div className="flex items-center gap-2 mb-2">
                      <FileText className="w-5 h-5 text-navy" />
                      <h4 className="font-medium text-sm">Transaction Classification</h4>
                    </div>
                    <p className="text-xs text-muted-foreground mb-2">
                      Classify all trust transactions by category
                    </p>
                    <span className="badge-trust">10 points</span>
                  </div>

                  <div className="p-4 border border-navy/10">
                    <div className="flex items-center gap-2 mb-2">
                      <ShieldAlert className="w-5 h-5 text-navy" />
                      <h4 className="font-medium text-sm">Separation Alert Health</h4>
                    </div>
                    <p className="text-xs text-muted-foreground mb-2">
                      No active separation of trust assets detected
                    </p>
                    <span className="badge-trust">15 points</span>
                  </div>
                </div>

                {/* Risk Penalty explanation */}
                <div className="mt-6 pt-6 border-t border-navy/10">
                  <p className="label-trust mb-3">Risk Adjustments</p>
                  <p className="text-sm text-muted-foreground mb-3">
                    Your governance score is adjusted by risk findings from your Risk Dashboard.
                    Penalties are capped by severity tier, and critical findings impose a hard floor of 50.
                  </p>
                  <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                    <div className="p-2 border border-error/20 bg-error/5 text-center">
                      <p className="font-mono text-sm text-error">-20 pts</p>
                      <p className="text-xs text-muted-foreground">Critical (per finding)</p>
                    </div>
                    <div className="p-2 border border-error/10 bg-error/5 text-center">
                      <p className="font-mono text-sm text-error">-12 pts</p>
                      <p className="text-xs text-muted-foreground">High (capped at -25)</p>
                    </div>
                    <div className="p-2 border border-warning/20 bg-warning/5 text-center">
                      <p className="font-mono text-sm text-warning">-5 pts</p>
                      <p className="text-xs text-muted-foreground">Medium (capped at -15)</p>
                    </div>
                    <div className="p-2 border border-navy/10 text-center">
                      <p className="font-mono text-sm text-muted-foreground">-2 pts</p>
                      <p className="text-xs text-muted-foreground">Low (capped at -10)</p>
                    </div>
                  </div>
                </div>

                {/* Color coding guide */}
                <div className="mt-6 pt-6 border-t border-navy/10">
                  <p className="label-trust mb-3">Score Ranges</p>
                  <div className="flex gap-6">
                    <div className="flex items-center gap-2">
                      <div className="w-4 h-4 bg-success"></div>
                      <span className="text-sm">85-100: Excellent</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <div className="w-4 h-4 bg-warning"></div>
                      <span className="text-sm">65-84: Needs Attention</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <div className="w-4 h-4 bg-error"></div>
                      <span className="text-sm">Below 65: Critical</span>
                    </div>
                  </div>
                </div>
              </div>
              {/* Hidden Insights — Manually Restore */}
              <div className="card-trust mt-8">
                <div className="flex items-center justify-between mb-4">
                  <div>
                    <h3 className="font-serif text-xl text-navy">Hidden Recommendations</h3>
                    <p className="text-sm text-muted-foreground">
                      Insights you've dismissed. Restore them to bring them back.
                    </p>
                  </div>
                </div>
                <HiddenInsightsPanel trustId={selectedTrust?.trust_id} />
              </div>

              {/* Educational Resources */}
              <div className="mt-8">
                <EducationalPanel trustId={selectedTrust?.trust_id} healthScore={governance?.total_score} />
              </div>
            </>
          )}
    </div>
  );
}

// Sub-component: Hidden Insights Panel (self-contained)
function HiddenInsightsPanel({ trustId }) {
  const [dismissed, setDismissed] = useState([]);
  const [loading, setLoading] = useState(false);
  // Same race as the page-level loader: a late /insights/dismissed response
  // for trust A would list A's hidden recommendations under trust B.
  const beginRequest = useTrustScopedRequest(trustId);

  useEffect(() => {
    if (trustId) loadDismissed();
  }, [trustId]);

  const loadDismissed = async () => {
    const isCurrent = beginRequest('dismissed');
    setLoading(true);
    try {
      const response = await fetchWithAuth(`/insights/dismissed?trust_id=${trustId}`);
      if (!isCurrent()) return;
      if (response.ok) {
        const data = await response.json();
        if (!isCurrent()) return;
        setDismissed(data.dismissed_insights || []);
      }
    } catch (error) {
      if (!isCurrent()) return;
      console.error('Failed to load dismissed insights:', error);
    } finally {
      if (isCurrent()) setLoading(false);
    }
  };

  // Risk dismissals are stored as 'risk:<finding_type>' — show them with a
  // friendly label ('no_benevolence_policy' -> 'No Benevolence Policy').
  const formatCriterionName = (criterionName) => {
    if (!criterionName) return criterionName;
    if (!criterionName.startsWith('risk:')) return criterionName;
    const type = criterionName.slice('risk:'.length);
    return type
      .split('_')
      .filter(Boolean)
      .map(word => word.charAt(0).toUpperCase() + word.slice(1))
      .join(' ');
  };

  const restoreInsight = async (criterionName) => {
    try {
      const response = await fetchWithAuth('/insights/restore', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ trust_id: trustId, criterion_name: criterionName })
      });
      if (response.ok) {
        toast.success(`${formatCriterionName(criterionName)} restored`);
        setDismissed(prev => prev.filter(d => d.criterion_name !== criterionName));
      } else {
        const data = await response.json();
        showError(toast, new Error(data.detail || 'Failed to restore'), { operation: 'restore', page: 'Governance' });
      }
    } catch (error) {
      console.error('Failed to restore insight:', error);
      showError(toast, error, { operation: 'restore', page: 'Governance' });
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-8">
        <RefreshCw className="w-5 h-5 animate-spin text-gold mr-2" />
        <span className="text-sm text-muted-foreground">Loading hidden recommendations...</span>
      </div>
    );
  }

  if (dismissed.length === 0) {
    return (
      <div className="p-4 bg-success/10 border border-success/20 text-center">
        <p className="text-sm text-success">
          No hidden recommendations. Everything is visible.
        </p>
      </div>
    );
  }

  const INSIGHT_ICONS = {
    'Quarterly Minutes': FileText,
    'Task Compliance': Calendar,
    'Compensation Alignment': Wallet,
    'Distribution Documentation': DollarSign,
    'Annual Review': TrendingUp
  };

  return (
    <div className="space-y-3">
      {dismissed.map((item, index) => {
        const Icon = INSIGHT_ICONS[item.criterion_name] || Shield;
        const displayName = formatCriterionName(item.criterion_name);
        return (
          <div
            key={index}
            className="flex items-center justify-between p-4 border border-navy/10 bg-navy/5"
            data-testid={`hidden-insight-${index}`}
          >
            <div className="flex items-center gap-3">
              <div className="w-8 h-8 bg-navy/10 flex items-center justify-center">
                <Icon className="w-4 h-4 text-navy" />
              </div>
              <div>
                <p className="font-medium text-sm text-navy">{displayName}</p>
                <p className="text-xs text-muted-foreground">
                  Dismissed {safeFormatDate(item.dismissed_at, 'MMM d, yyyy')}
                </p>
              </div>
            </div>
            <Button
              onClick={() => restoreInsight(item.criterion_name)}
              size="sm"
              variant="outline"
              className="btn-secondary"
              data-testid={`restore-insight-${index}`}
            >
              <RefreshCw className="w-3 h-3 mr-1" />
              Restore
            </Button>
          </div>
        );
      })}
    </div>
  );
}
