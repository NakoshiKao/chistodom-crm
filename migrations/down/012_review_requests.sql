-- Откат 012: журнал просьб об отзыве убирается (перед откатом делается резервная копия)
DROP INDEX IF EXISTS idx_review_requests_lead;
DROP TABLE review_requests;
