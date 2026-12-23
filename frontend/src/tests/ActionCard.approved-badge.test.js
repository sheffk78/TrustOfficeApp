/**
 * Regression: a card must never claim "Approved" when the write failed.
 *
 * Live prod evidence 2026-12-23: 9 cards carried
 * confirmation_status="approved" AND execution_result.success=false.
 * The card rendered a gold "Approved" badge directly above an amber
 * "Could not save" line — it asserted both things at once.
 *
 * "approved" is the member's decision, not the write's outcome. The badge
 * must follow the write.
 */
import '@testing-library/jest-dom';
import { render, screen, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ActionCard from '../components/ActionCard';

afterEach(cleanup);

const baseCard = {
  type: 'contribute_asset_preview',
  status: 'approved',
  data: {
    description: 'Chase savings account',
    value: 12000,
  },
};

function renderCard(card) {
  return render(
    <MemoryRouter>
      <ActionCard card={card} />
    </MemoryRouter>
  );
}

describe('ActionCard approved badge', () => {
  test('shows Approved when the write succeeded', () => {
    renderCard({
      ...baseCard,
      execution_result: { success: true, record_name: 'Chase savings account' },
    });
    expect(screen.getByText(/^Approved$/i)).toBeInTheDocument();
  });

  test('does NOT show Approved when the write failed', () => {
    renderCard({
      ...baseCard,
      execution_result: { success: false, error: 'Unknown action type: contribute_asset' },
    });
    expect(screen.queryByText(/^Approved$/i)).not.toBeInTheDocument();
  });

  test('labels a failed card "Not saved" in place of the approval badge', () => {
    renderCard({
      ...baseCard,
      execution_result: { success: false, error: 'Unknown action type: contribute_asset' },
    });
    expect(screen.getByText(/Not saved/i)).toBeInTheDocument();
  });

  test('surfaces the failure reason instead of a success claim', () => {
    renderCard({
      ...baseCard,
      execution_result: { success: false, error: 'Unknown action type: contribute_asset' },
    });
    expect(screen.getByText(/Could not save/i)).toBeInTheDocument();
    expect(screen.getByText(/Unknown action type/i)).toBeInTheDocument();
  });

  test('shows Approved when there is no execution result yet (approved, not executed)', () => {
    // Legacy cards predating execution_result still deserve their badge.
    renderCard({ ...baseCard, execution_result: undefined });
    expect(screen.getByText(/^Approved$/i)).toBeInTheDocument();
  });
});
