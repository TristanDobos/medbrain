"""Question answering over one patient's medication facts.

The model only chooses which facts are relevant. It writes none of the answer:
Python checks the chosen IDs and renders every sentence from the retrieved data.
"""
