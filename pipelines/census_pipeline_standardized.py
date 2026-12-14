"""
Hand-standardized version of census_pipeline.py: the tracker.analyze_changes(df)
calls LLM_formatter.standardize() is supposed to insert after each block
following tracker.subscribe(), added by hand. Written last session as a
workaround for LLM_formatter.standardize() reproducibly failing against the
local Ollama model on this specific pipeline (see docs/upstream-issues.md
and NOTES.md); kept here as a stable file so `.\proxai demo` can run this
pipeline via --use_manual_code without regenerating it from the LLM each
time. If census_pipeline.py's own logic changes, this needs updating too --
it is not regenerated automatically.
"""
import pandas as pd


def stratified_sample(df, frac):
    """
    Perform stratified sampling on a DataFrame.
    """
    if frac > 0.0 and frac < 1.0:
        # Infer categorical columns for stratification
        stratify_columns = df.select_dtypes(include=['object']).columns.tolist()

        # Check if any class in stratify columns has fewer than 2 members
        for col in stratify_columns:
            value_counts = df[col].value_counts()
            if value_counts.min() >= 2:
                # Perform stratified sampling for this column
                stratified_df = df.groupby(col, group_keys=False).apply(lambda x: x.sample(frac=frac))
                return stratified_df.reset_index(drop=True)

        # If no suitable stratification column is found, fall back to random sampling
        sampled_df = df.sample(frac=frac).reset_index(drop=True)
    else:
        sampled_df = df
    return sampled_df


def run_pipeline(args, tracker) -> None:

    input_path = args.dataset
    df = pd.read_csv(input_path)

    # Assign names to columns
    names = ['age', 'workclass', 'fnlwgt', 'education', 'education-num', 'marital-status', 'occupation', 'relationship',
             'race', 'sex', 'capital-gain', 'capital-loss', 'hours-per-week', 'native-country', 'label']

    df.columns = names

    if args.frac != 0.0:
        df = df.sample(frac=args.frac, random_state=42)

    # Subscribe dataframe
    df = tracker.subscribe(df)

    # Strip whitespace from categorical columns and replace '?' placeholders
    columns = ['workclass', 'education', 'marital-status', 'occupation', 'relationship', 'race', 'sex', 'native-country',
           'label']
    df[columns] = df[columns].map(str.strip)
    df = df.replace('?', 0)
    tracker.analyze_changes(df)

    # One-hot encode the 'education' column
    columns = ['education']
    for i, col in enumerate(columns):
        dummies = pd.get_dummies(df[col])
        df_dummies = dummies.add_prefix(col + '_')
        df = df.join(df_dummies)
        df = df.drop([col], axis=1)
    tracker.analyze_changes(df)

    # Recode 'sex' and 'label' to 0/1
    df = df.replace({'sex': {'Male': 1, 'Female': 0}, 'label': {'<=50K': 0, '>50K': 1}})
    tracker.analyze_changes(df)

    # Drop the 'fnlwgt' column
    df = df.drop(['fnlwgt'], axis=1)
    tracker.analyze_changes(df)

    # Rename 'hours-per-week' to 'hw'
    df = df.rename(columns={'hours-per-week': 'hw'})
    tracker.analyze_changes(df)
