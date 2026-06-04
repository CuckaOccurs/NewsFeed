# Contributing to NewsFeed

Thank you for your interest in contributing to NewsFeed! This project is designed for journalists, investigators, and developers building tools for public interest research.

## Code of Conduct

This project is committed to providing a welcoming and inclusive environment. All contributors are expected to:

- Be respectful and professional
- Focus on the work, not the person
- Support others in their efforts
- Report harassment or violations

## How to Contribute

### Reporting Bugs

1. Check existing issues first — your bug might already be reported
2. Create an issue with:
   - Clear description of the problem
   - Steps to reproduce
   - Expected vs. actual behavior
   - Your environment (OS, Python version, etc.)
   - Relevant logs or error messages

### Suggesting Features

1. Check existing issues and discussions
2. Describe the use case and expected behavior
3. Explain why this feature would be useful
4. Suggest possible implementation approach (optional)

### Submitting Code

1. Fork the repository
2. Create a feature branch: `git checkout -b feature/your-feature-name`
3. Make your changes
4. Test thoroughly (especially core feed fetching and database operations)
5. Keep commits atomic and descriptive
6. Push to your fork
7. Submit a pull request with:
   - Clear description of changes
   - Reference to related issues
   - Testing notes

### Code Style

- Follow PEP 8 for Python
- Use descriptive variable/function names
- Add docstrings to functions
- Comment complex logic
- Keep functions focused and testable

### Security Considerations

**Important:** If you find a security vulnerability:

1. Do NOT create a public issue
2. Email security details to maintainers privately
3. Include reproduction steps and impact assessment
4. Allow reasonable time for fix before disclosure

NewsFeed handles investigative data. Security is critical.

## Development Setup

```bash
# Clone
git clone https://github.com/[user]/newsfeed.git
cd newsfeed

# Setup environment
python -m venv venv
source venv/bin/activate  # or `venv\Scripts\activate` on Windows
pip install -r requirements.txt

# Run
python app.py

# Test (when test suite is added)
pytest
```

## Testing

Please test your changes:

1. **Manual testing**:
   - Add a test feed
   - Verify articles fetch and score correctly
   - Test database operations
   - Check UI responsiveness

2. **Database**: 
   - Verify schema changes don't break existing databases
   - Test data persistence across restarts

3. **API**:
   - Test all affected endpoints
   - Verify error handling
   - Check response formats

## Documentation

When adding features:

1. Update README.md if user-facing
2. Add docstrings to new functions
3. Comment complex logic
4. Update API docs if adding endpoints
5. Add to CHANGELOG.md (in Unreleased section)

## Commit Messages

Use clear, descriptive commit messages:

```
feat: Add article relationship discovery
fix: Resolve database lock on concurrent requests
docs: Update API documentation
refactor: Simplify keyword scoring logic
test: Add feed parser tests
```

## Pull Request Process

1. Update documentation (README, docstrings, etc.)
2. Add any new dependencies to requirements.txt
3. Ensure code follows style guidelines
4. Include test results or manual testing notes
5. Reference related issues
6. Describe what/why/how of changes

Your PR will be reviewed by maintainers. We may suggest changes or improvements.

## Questions?

- Open an issue for general questions
- Check README and documentation first
- Check existing issues for similar questions

---

Thank you for making NewsFeed better for everyone! 🙏
