tickets = []
completed_operations = {}


def create_ticket(issue_id, operation_id):
    if operation_id in completed_operations:
        return completed_operations[operation_id]

    ticket = {
        "ticket_id": len(tickets) + 1,
        "issue_id": issue_id
    }

    tickets.append(ticket)
    completed_operations[operation_id] = ticket

    return ticket


# First execution
create_ticket("ISSUE-123", "OP-001")

# Simulate application memory loss after restart
completed_operations.clear()

# Agent retries the same operation
create_ticket("ISSUE-123", "OP-001")

print(tickets)
