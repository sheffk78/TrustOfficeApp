import React, { useMemo } from 'react';
import { Link } from 'react-router-dom';
import {
  CalendarClock,
  AlertCircle,
  Clock,
  ArrowRight,
  Calendar,
  Inbox,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { parseISO, differenceInDays, addDays, startOfWeek, endOfWeek, isWithinInterval } from 'date-fns';

/**
 * DeadlineInbox — prioritized list view with urgency styling.
 *
 * Props:
 *   deadlines: Array<{
 *     id: string,
 *     title: string,
 *     due_date: string (YYYY-MM-DD),
 *     category?: string,
 *     priority?: string,
 *     status?: string,
 *     link?: string,
 *   }>
 *   loading?: boolean
 *   className?: string
 *   onItemClick?: (deadline) => void
 */
export default function DeadlineInbox({ deadlines = [], loading, className, onItemClick }) {
  const groups = useMemo(() => {
    const today = new Date();
    const weekStart = startOfWeek(today, { weekStartsOn: 1 });
    const weekEnd = endOfWeek(today, { weekStartsOn: 1 });

    const overdue = [];
    const thisWeek = [];
    const later = [];

    for (const d of deadlines) {
      const due = d.due_date ? parseISO(d.due_date) : null;
      if (!due) {
        later.push(d);
        continue;
      }

      const daysRemaining = differenceInDays(due, today);
      const isOverdue = daysRemaining < 0 || d.status === 'overdue';
      const isThisWeek = isWithinInterval(due, { start: weekStart, end: weekEnd });

      if (isOverdue) {
        overdue.push(d);
      } else if (isThisWeek || daysRemaining <= 7) {
        thisWeek.push(d);
      } else {
        later.push(d);
      }
    }

    const sortFn = (a, b) => {
      const aDate = a.due_date || '';
      const bDate = b.due_date || '';
      return aDate.localeCompare(bDate);
    };

    return {
      overdue: overdue.sort(sortFn),
      thisWeek: thisWeek.sort(sortFn),
      later: later.sort(sortFn),
    };
  }, [deadlines]);

  if (loading) {
    return (
      <div className={cn('rounded-xl border bg-card text-card-foreground shadow p-6', className)} data-testid="deadline-inbox-loading">
        <div className="flex items-center gap-2 mb-4">
          <Inbox className="w-4 h-4 text-navy animate-pulse" />
          <span className="label-trust text-navy">Deadline Inbox</span>
        </div>
        <div className="space-y-2">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-10 bg-muted/50 rounded animate-pulse" />
          ))}
        </div>
      </div>
    );
  }

  const totalCount = deadlines.length;

  const renderItem = (deadline) => {
    const due = deadline.due_date ? parseISO(deadline.due_date) : null;
    const daysRemaining = due ? differenceInDays(due, new Date()) : null;
    const isOverdue = daysRemaining !== null && daysRemaining < 0;

    const priorityDot = (() => {
      switch ((deadline.priority || '').toLowerCase()) {
        case 'critical':
          return 'bg-error';
        case 'high':
          return 'bg-orange-500';
        case 'medium':
          return 'bg-warning';
        default:
          return 'bg-muted-foreground/40';
      }
    })();

    const urgencyBorder = isOverdue
      ? 'border-error/30 bg-error/5 hover:border-error/50'
      : daysRemaining !== null && daysRemaining <= 7
      ? 'border-warning/30 bg-warning/5 hover:border-warning/50'
      : 'border-border hover:border-navy/30';

    const ItemWrapper = deadline.link ? Link : 'div';
    const wrapperProps = deadline.link
      ? { to: deadline.link, className: 'block', onClick: () => onItemClick?.(deadline) }
      : { className: 'block', onClick: () => onItemClick?.(deadline) };

    return (
      <ItemWrapper
        key={deadline.id}
        {...wrapperProps}
        data-testid={`deadline-item-${deadline.id}`}
      >
        <div
          className={cn(
            'flex items-center justify-between p-3 border rounded-lg transition-colors cursor-pointer',
            urgencyBorder
          )}
        >
          <div className="flex items-center gap-3 min-w-0">
            <div className={cn('w-2 h-2 rounded-full shrink-0', priorityDot)} />
            <div className="min-w-0">
              <p className="text-sm font-medium truncate">{deadline.title}</p>
              <div className="flex items-center gap-2 mt-0.5">
                {deadline.category && (
                  <span className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground/70 bg-muted px-1.5 py-0.5 rounded">
                    {deadline.category}
                  </span>
                )}
                <span className="text-xs text-muted-foreground flex items-center gap-1">
                  <Calendar className="w-3 h-3" />
                  {deadline.due_date}
                </span>
              </div>
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0 ml-2">
            {isOverdue && (
              <span className="text-[10px] font-mono uppercase tracking-wider text-error bg-error/10 px-2 py-0.5 rounded">
                Overdue
              </span>
            )}
            {daysRemaining !== null && daysRemaining >= 0 && daysRemaining <= 7 && (
              <span className="text-[10px] font-mono uppercase tracking-wider text-warning bg-warning/10 px-2 py-0.5 rounded">
                {daysRemaining === 0 ? 'Today' : `${daysRemaining}d`}
              </span>
            )}
            {deadline.link && (
              <ArrowRight className="w-3.5 h-3.5 text-muted-foreground/50" />
            )}
          </div>
        </div>
      </ItemWrapper>
    );
  };

  return (
    <div
      className={cn('rounded-xl border bg-card text-card-foreground shadow p-4', className)}
      data-testid="deadline-inbox"
    >
      {/* Header */}
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2">
          <Inbox className="w-4 h-4 text-navy" />
          <span className="label-trust text-navy">Deadline Inbox</span>
          {totalCount > 0 && (
            <span className="text-xs text-muted-foreground font-mono">({totalCount})</span>
          )}
        </div>
      </div>

      {totalCount === 0 ? (
        <div className="text-center py-8 text-muted-foreground">
          <CalendarClock className="w-8 h-8 mx-auto mb-2 opacity-40" />
          <p className="text-sm">No upcoming deadlines</p>
        </div>
      ) : (
        <div className="space-y-4">
          {/* Overdue */}
          {groups.overdue.length > 0 && (
            <div>
              <h4 className="text-[10px] font-mono uppercase tracking-wider text-error mb-2 flex items-center gap-1.5">
                <AlertCircle className="w-3 h-3" />
                Overdue
              </h4>
              <div className="space-y-1.5">{groups.overdue.map(renderItem)}</div>
            </div>
          )}

          {/* This Week */}
          {groups.thisWeek.length > 0 && (
            <div>
              <h4 className="text-[10px] font-mono uppercase tracking-wider text-warning mb-2 flex items-center gap-1.5">
                <Clock className="w-3 h-3" />
                This Week
              </h4>
              <div className="space-y-1.5">{groups.thisWeek.map(renderItem)}</div>
            </div>
          )}

          {/* Later */}
          {groups.later.length > 0 && (
            <div>
              <h4 className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground mb-2 flex items-center gap-1.5">
                <Calendar className="w-3 h-3" />
                Later
              </h4>
              <div className="space-y-1.5">{groups.later.map(renderItem)}</div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
