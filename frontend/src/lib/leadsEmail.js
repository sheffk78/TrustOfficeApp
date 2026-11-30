import { fetchWithAuth } from '@/utils/api';

const leadsEmailService = {
  inbox: async (page = 1, per_page = 25, unread = false) => {
    const response = await fetchWithAuth(`/leads-email/inbox?page=${page}&per_page=${per_page}&unread=${unread}`);
    if (!response.ok) throw new Error('Failed to load inbox');
    return response.json();
  },
  message: async (uid) => {
    const response = await fetchWithAuth(`/leads-email/messages/${uid}`);
    if (!response.ok) throw new Error('Failed to load message');
    return response.json();
  },
  compose: async (data) => {
    const response = await fetchWithAuth('/leads-email/compose', {
      method: 'POST',
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json().catch(() => ({}));
      throw new Error(err.detail || 'Failed to send email');
    }
    return response.json();
  },
  reply: async (data) => {
    const response = await fetchWithAuth('/leads-email/reply', {
      method: 'POST',
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const err = await response.json().catch(() => ({}));
      throw new Error(err.detail || 'Failed to send reply');
    }
    return response.json();
  },
  search: async (q) => {
    const response = await fetchWithAuth(`/leads-email/search?q=${encodeURIComponent(q)}`);
    if (!response.ok) throw new Error('Failed to search');
    return response.json();
  },
  markSeen: async (uid) => {
    const response = await fetchWithAuth(`/leads-email/messages/${uid}/seen`, { method: 'POST' });
    if (!response.ok) throw new Error('Failed to mark seen');
    return response.json();
  },
};

export default leadsEmailService;
